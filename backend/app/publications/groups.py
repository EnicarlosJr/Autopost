"""Fila por grupo: resumo de cada grupo do WhatsApp, horários remarcados na agenda do grupo, pausa e preços.

Tudo usa a agenda do grupo (group_schedules: janela, limite por dia e intervalo), a mesma das campanhas e das
ofertas copiadas "como campanha"."""
from datetime import datetime, timedelta, timezone
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from app.models.product import Product
from app.models.publication import Publication
from app.models.search import GroupSchedule
from app.publications.service import approval_required, as_utc, initial_status, now, price_check_minutes, record_event

UNSENT = ("pending", "awaiting_approval", "approved", "scheduled")
MOVABLE = ("approved", "scheduled")


def _day_start(at: datetime) -> datetime:
    from app.searches.service import local_zone
    return at.astimezone(local_zone()).replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)


def is_paused(db: Session, group: str) -> bool:
    schedule = db.scalar(select(GroupSchedule).where(GroupSchedule.group_name == group))
    return schedule is not None and schedule.active is False


def _stale(product: Product | None, limit: datetime) -> bool:
    if product is None:
        return False
    captured = as_utc(product.captured_at)
    return captured is None or captured < limit


def overview(db: Session, at: datetime | None = None) -> list[dict]:
    """Um resumo por grupo: o que espera, o que sai agora, próximo envio, enviadas hoje x limite e preços velhos."""
    from app.searches.service import group_schedule
    at = at or now()
    day_start = _day_start(at)
    stale_limit = at - timedelta(minutes=price_check_minutes())
    rows = list(db.execute(select(Publication, Product).join(Product, Product.id == Publication.product_id, isouter=True)
                           .where(Publication.group_name != "",
                                  (Publication.status.in_(UNSENT + ("paused", "sending")))
                                  | (func.coalesce(Publication.sent_at, Publication.created_at) >= day_start))).all())
    names = {p.group_name for p, _ in rows} | set(db.scalars(select(GroupSchedule.group_name)))
    out = {g: {"group": g, "awaiting": 0, "ready": 0, "scheduled": 0, "paused": 0, "sending": 0, "sent_today": 0,
               "failed_today": 0, "stale": 0, "unavailable": 0, "campaign": 0, "next_at": None, "last_sent_at": None}
           for g in names if g}
    for p, product in rows:
        row = out[p.group_name]
        status = p.status
        if status in ("pending", "awaiting_approval"):
            row["awaiting"] += 1
        elif status == "approved":
            row["ready"] += 1
        elif status in ("scheduled", "paused", "sending"):
            row[status] += 1
        elif status == "sent" and p.sent_at and as_utc(p.sent_at) >= day_start:
            row["sent_today"] += 1
            if row["last_sent_at"] is None or as_utc(p.sent_at) > row["last_sent_at"]:
                row["last_sent_at"] = as_utc(p.sent_at)
        elif status == "failed" and as_utc(p.created_at) >= day_start:
            row["failed_today"] += 1
        if status in MOVABLE:
            when = as_utc(p.scheduled_at) if status == "scheduled" and p.scheduled_at else at
            if row["next_at"] is None or when < row["next_at"]:
                row["next_at"] = when
            if p.campaign_id:
                row["campaign"] += 1
        if status in UNSENT + ("paused",) and product is not None:
            if product.availability == "indisponível":
                row["unavailable"] += 1
            elif _stale(product, stale_limit):
                row["stale"] += 1
    for name, row in out.items():
        schedule = group_schedule(db, name)
        row.update(paused_group=schedule.active is False, max_per_day=schedule.max_per_day, gap_minutes=schedule.gap_minutes,
                   start_hour=schedule.start_hour, end_hour=schedule.end_hour,
                   pending=row["awaiting"] + row["ready"] + row["scheduled"] + row["paused"])
    return sorted(out.values(), key=lambda r: (-r["pending"], r["group"].casefold()))


def respace(db: Session, group: str, at: datetime | None = None) -> dict:
    """Remarca as publicações do grupo que esperam (fora das campanhas) nos próximos horários livres da agenda
    do grupo, na ordem em que estavam. Junta ofertas de origens diferentes (copiadas, buscas, avulsas) sem
    encavalar. As de campanha ficam onde estão (o plano da campanha manda) e ocupam o horário delas."""
    from app.searches.service import next_slots
    at = at or now()
    rows = list(db.scalars(select(Publication).where(Publication.group_name == group, Publication.status.in_(MOVABLE),
                                                     Publication.campaign_id.is_(None))
                           .order_by(func.coalesce(Publication.scheduled_at, Publication.approved_at, Publication.created_at),
                                     Publication.id)))
    if not rows:
        return {"moved": 0, "first": None, "last": None}
    slots = next_slots(db, group, len(rows), start=at + timedelta(minutes=1), exclude_ids={p.id for p in rows})
    require = approval_required(db)
    for publication, slot in zip(rows, slots):
        publication.scheduled_at = slot
        publication.status = initial_status(publication, require)
    record_event(db, "painel", "publications.respace", None, "ok",
                 f'Grupo "{group}": {len(slots)} publicação(ões) remarcada(s) na agenda do grupo')
    return {"moved": len(slots), "first": slots[0] if slots else None, "last": slots[-1] if slots else None}


def pause(db: Session, group: str) -> int:
    """Pausa o grupo: nada novo entra (campanhas, ofertas copiadas) e o que esperava fica em espera."""
    schedule = db.scalar(select(GroupSchedule).where(GroupSchedule.group_name == group))
    if schedule is None:
        from app.searches.service import group_schedule
        schedule = group_schedule(db, group)
        db.add(schedule)
    schedule.active = False
    rows = list(db.scalars(select(Publication).where(Publication.group_name == group, Publication.status.in_(UNSENT))))
    for p in rows:
        p.status = "paused"
    record_event(db, "painel", "publications.group_pause", None, "paused", f'Grupo "{group}" pausado ({len(rows)} em espera)')
    return len(rows)


def resume(db: Session, group: str) -> dict:
    """Retoma o grupo e remarca o que estava em espera a partir de agora (campanha pausada continua pausada)."""
    from app.models.campaign import Campaign
    schedule = db.scalar(select(GroupSchedule).where(GroupSchedule.group_name == group))
    if schedule is not None:
        schedule.active = True
    rows = list(db.scalars(select(Publication).where(Publication.group_name == group, Publication.status == "paused")))
    back = 0
    require = approval_required(db)
    for p in rows:
        if p.campaign_id:
            campaign = db.get(Campaign, p.campaign_id)
            if campaign is not None and campaign.status == "paused":
                continue
        p.scheduled_at = None
        p.status = initial_status(p, require)
        back += 1
    db.flush()
    result = respace(db, group)
    # As de campanha voltam sem horário: entram na agenda do grupo como as demais.
    campaign_rows = [p for p in rows if p.campaign_id and p.status == "approved"]
    if campaign_rows:
        from app.searches.service import next_slots
        slots = next_slots(db, group, len(campaign_rows), start=now() + timedelta(minutes=1), exclude_ids={p.id for p in campaign_rows})
        for p, slot in zip(campaign_rows, slots):
            p.scheduled_at = slot
            p.status = initial_status(p, require)
    record_event(db, "painel", "publications.group_resume", None, "ok", f'Grupo "{group}" retomado ({back} de volta à fila)')
    return {"resumed": back, **result}


def stale_products(db: Session, group: str | None = None, ahead_minutes: int | None = None, limit: int = 50) -> list[dict]:
    """Produtos das publicações que esperam com o preço lido há mais tempo que o limite (ou nunca lido),
    na ordem de envio. `ahead_minutes`: só as que saem nesse prazo (a extensão confere com antecedência)."""
    at = now()
    stale_limit = at - timedelta(minutes=price_check_minutes())
    stmt = (select(Publication, Product).join(Product, Product.id == Publication.product_id)
            .where(Publication.status.in_(MOVABLE + ("awaiting_approval", "pending")),
                   Product.availability != "indisponível",
                   (Product.captured_at.is_(None)) | (Product.captured_at < stale_limit),
                   # Shopee: o servidor confere pela API (stores.service.refresh_upcoming), não a extensão.
                   ~Product.original_url.startswith("https://shopee.com.br/product/"))
            .order_by(func.coalesce(Publication.scheduled_at, Publication.approved_at, Publication.created_at), Publication.id))
    if group:
        stmt = stmt.where(Publication.group_name == group)
    if ahead_minutes is not None:
        stmt = stmt.where(Publication.status.in_(MOVABLE),
                          (Publication.scheduled_at.is_(None)) | (Publication.scheduled_at <= at + timedelta(minutes=ahead_minutes)))
    out, seen = [], set()
    for publication, product in db.execute(stmt.limit(500)).all():
        if product.id in seen:
            continue
        seen.add(product.id)
        out.append({"product_id": product.id, "title": product.title, "original_url": product.original_url,
                    "affiliate_url": product.affiliate_url, "publication_id": publication.id,
                    "group_name": publication.group_name, "captured_at": product.captured_at})
        if len(out) >= limit:
            break
    return out


def _where(product: Product) -> str:
    store = product.marketplace or "Mercado Livre"
    return "na Shopee" if store == "Shopee" else ("na Amazon" if store == "Amazon" else f"no {store}")


def fail_unavailable(db: Session, product: Product) -> int:
    """Produto esgotado ou pausado na conferência antecipada: o que esperava dele vai para Falhas com o motivo."""
    if product.availability != "indisponível":
        return 0
    rows = list(db.scalars(select(Publication).where(Publication.product_id == product.id,
                                                     Publication.status.in_(UNSENT + ("paused",)))))
    for p in rows:
        p.status = "failed"
        p.last_error = f"Produto esgotado ou anúncio pausado {_where(product)} (conferido antes do envio)."
    return len(rows)
