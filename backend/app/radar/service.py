"""Radar diário: buscas de todos os nichos rodadas pela extensão no horário escolhido, e a tela "Ofertas do dia".

As buscas são as mesmas das campanhas (filtros, categorias, área de ofertas), só que sem campanha: ficam com o
dono e a data (`campaign_searches.radar_date`). Como os mesmos anúncios são lidos todo dia, o histórico de preço
cresce sozinho e alimenta o termômetro (app.radar.thermometer).
"""
import json
from datetime import date, datetime, timedelta, timezone
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from app.models.campaign import CampaignSearch, CampaignSearchResult, RadarSettings
from app.models.catalog import Niche
from app.models.search import GroupSchedule, Listing, PricePoint
from app.radar.thermometer import VERDICTS, measure
from app.searches import ranking
from app.searches.service import as_utc, local_zone
from app.products.urls import normalize_product_url

SOURCES = ("search", "offers")
TRUST = {   # mesmos níveis da busca da campanha
    "off": {"trust": "off", "min_sold": 0, "min_rating": None, "official_or_full": False, "exclude_suspicious": False},
    "basic": {"trust": "basic", "min_sold": 50, "min_rating": 4.0, "official_or_full": False, "exclude_suspicious": True},
    "high": {"trust": "high", "min_sold": 500, "min_rating": 4.5, "official_or_full": True, "exclude_suspicious": True},
}
OFFERS_PAGES = 2        # páginas de ofertas por nicho no radar (as mesmas todo dia, para formar histórico)
MAX_OFFERS = 400


def now() -> datetime:
    return datetime.now(timezone.utc)


def today() -> date:
    return now().astimezone(local_zone()).date()


def settings_of(db: Session, owner_id: int) -> RadarSettings:
    row = db.get(RadarSettings, owner_id)
    if row is None:
        row = RadarSettings(owner_id=owner_id, enabled=False, start_hour=5, niche_ids="[]",
                            sources=json.dumps(list(SOURCES)), trust="basic")
        db.add(row); db.flush()
    return row


def _list(text: str) -> list:
    try:
        value = json.loads(text or "[]")
    except ValueError:
        return []
    return value if isinstance(value, list) else []


def settings_read(db: Session, row: RadarSettings) -> dict:
    return {"enabled": row.enabled, "start_hour": row.start_hour, "niche_ids": _list(row.niche_ids),
            "sources": [s for s in _list(row.sources) if s in SOURCES], "trust": row.trust,
            "last_run_date": row.last_run_date.isoformat() if row.last_run_date else None,
            "status": run_status(db, row.owner_id, row.last_run_date or today())}


def run_status(db: Session, owner_id: int, day: date) -> dict:
    counts = dict(db.execute(select(CampaignSearch.status, func.count()).where(
        CampaignSearch.owner_id == owner_id, CampaignSearch.radar_date == day).group_by(CampaignSearch.status)).all())
    return {"date": day.isoformat(), "total": sum(counts.values()), "waiting": counts.get("queued", 0) + counts.get("running", 0),
            "done": counts.get("done", 0) + counts.get("no_results", 0), "failed": counts.get("failed", 0)}


def group_niches(db: Session, owner_id: int, group: str) -> list[int]:
    """Nichos do dono ligados ao grupo do WhatsApp (em Grupos e nichos)."""
    from app.searches.service import group_niche_ids
    schedule = db.scalar(select(GroupSchedule).where(GroupSchedule.group_name == group.strip()))
    ids = group_niche_ids(schedule) if schedule is not None else []
    return list(db.scalars(select(Niche.id).where(Niche.owner_id == owner_id, Niche.id.in_(ids)).order_by(Niche.name))) if ids else []


def run(db: Session, user, day: date | None = None, niche_ids: list[int] | None = None) -> dict:
    """Cria as buscas do radar (uma por nicho e fonte) na fila da extensão.

    niche_ids: só estes nichos (a busca de um grupo); sem eles, os nichos do radar (ou todos)."""
    from app.campaigns.router import SearchFilters, niche_searches   # evita import circular
    row = settings_of(db, user.id)
    day = day or today()
    if niche_ids is None:
        chosen = [int(i) for i in _list(row.niche_ids) if str(i).isdigit()]
        niche_ids = chosen or list(db.scalars(select(Niche.id).where(Niche.owner_id == user.id).order_by(Niche.name)))
    if not niche_ids:
        row.last_run_date = day
        return {"created": 0, "skipped": [], "message": "Crie nichos em Grupos e nichos para o radar ter o que buscar."}
    trust = TRUST.get(row.trust, TRUST["basic"])
    created, skipped = [], []
    for source in [s for s in _list(row.sources) if s in SOURCES] or ["search"]:
        filters = SearchFilters(source=source, offers_pages=OFFERS_PAGES, offers_rotate=False, skip_used_days=0, **trust)
        made, missed = niche_searches(db, user, niche_ids, filters, campaign_id=None, radar_date=day)
        created += made
        skipped += [n for n in missed if n not in skipped]
    row.last_run_date = day
    db.flush()
    return {"created": len(created), "skipped": skipped,
            "message": f"{len(created)} busca(s) na fila da extensão." if created else "Nenhum nicho com palavras ou categorias."}


def ensure_today(db: Session, user) -> None:
    """Chamado quando a extensão pede trabalho: no horário, cria o radar do dia (uma vez por dia)."""
    row = db.get(RadarSettings, user.id)
    if row is None or not row.enabled:
        return
    local = now().astimezone(local_zone())
    if local.hour >= max(0, min(23, row.start_hour)) and row.last_run_date != local.date():
        run(db, user, local.date())


def _history(db: Session, listing_ids: list[int]) -> dict[int, list[tuple[datetime, float]]]:
    out: dict[int, list] = {}
    if not listing_ids:
        return out
    since = now() - timedelta(days=30)
    for lid, seen, price in db.execute(select(PricePoint.listing_id, PricePoint.seen_at, PricePoint.price)
                                       .where(PricePoint.listing_id.in_(listing_ids), PricePoint.seen_at >= since)):
        out.setdefault(lid, []).append((as_utc(seen), price))
    return out


def latest_day(db: Session, owner_id: int) -> date | None:
    return db.scalar(select(func.max(CampaignSearch.radar_date)).where(CampaignSearch.owner_id == owner_id,
                                                                     CampaignSearch.radar_date.is_not(None)))


def offers(db: Session, owner_id: int, day: date) -> list[dict]:
    """Ofertas que passaram nos filtros no radar do dia: uma por grupo de parecidos, com termômetro, na ordem do que vale mais."""
    rows = db.execute(select(CampaignSearch, Listing)
                      .join(CampaignSearchResult, CampaignSearchResult.search_id == CampaignSearch.id)
                      .join(Listing, Listing.id == CampaignSearchResult.listing_id)
                      .where(CampaignSearch.owner_id == owner_id, CampaignSearch.radar_date == day,
                             CampaignSearchResult.matched.is_(True))).all()
    listings: dict[int, Listing] = {}
    niches: dict[int, list[str]] = {}
    for search, listing in rows:
        listings[listing.id] = listing
        name = search.niche_name or "Sem nicho"
        if name not in niches.setdefault(listing.id, []):
            niches[listing.id].append(name)
    history = _history(db, list(listings))
    moment = now()
    measured = {lid: measure(l.price, l.original_price, history.get(lid, []), as_utc(l.first_seen_at), moment)
                for lid, l in listings.items()}
    # O termômetro já dá o bônus do inédito; aqui entra só o cansaço (aparece todo dia, postado há pouco).
    from app.campaigns.search_service import posted_ages
    ages = posted_ages(db, ranking.POSTED_DAYS)
    tired = {lid: min(0.0, ranking.freshness(l.seen_days, ages.get(normalize_product_url(l.url)))) for lid, l in listings.items()}
    offers_ = [ranking.Offer(l.id, l.title, l.price, l.ml_category_id, l.catalog_product_id, l.seller,
                             measured[l.id].rank(l.score) + tired[l.id]) for l in listings.values()]
    groups = ranking.group_offers(offers_)
    out = []
    for lid, listing in listings.items():
        g = groups.get(lid)
        if g is not None and not g.best:
            continue                    # parecidos: fica só o representante (o resto aparece no tamanho do grupo)
        t = measured[lid]
        out.append({"listing_id": listing.id, "external_id": listing.external_id, "title": listing.title, "url": listing.url,
                    "image_url": listing.image_url, "price": listing.price, "original_price": listing.original_price,
                    "price_note": listing.price_note, "regular_price": listing.regular_price,
                    "discount_pct": listing.discount_pct, "rating": listing.rating, "sold": listing.sold,
                    "official_store": bool(listing.official_store), "fulfillment": bool(listing.fulfillment),
                    "free_shipping": bool(listing.free_shipping), "seller": listing.seller, "score": listing.score,
                    "rank": round(t.rank(listing.score) + tired[lid], 1), "niches": niches.get(lid, []),
                    "freshness": ranking.freshness_label(listing.seen_days, ages.get(normalize_product_url(listing.url))),
                    "group_size": g.size if g else 1, "thermometer": t.as_dict()})
    out.sort(key=lambda o: -o["rank"])
    return out[:MAX_OFFERS]


VERDICT_LABELS = VERDICTS
