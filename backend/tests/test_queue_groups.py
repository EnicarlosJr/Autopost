"""Ofertas copiadas "como campanha" (as do dia nos horários livres dos grupos) e a fila organizada por grupo."""
import json
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from app.models.product import Product
from app.models.publication import Publication
from app.models.search import GroupSchedule
from app.models.telegram import TelegramItem, TelegramSource
from app.publications import groups
from app.telegram import service
from tests.test_publication_flow import env  # noqa: F401  (fixture)

BRASILIA = ZoneInfo("America/Sao_Paulo")


def _daily_source(db, **kw):
    s = TelegramSource(owner_id=1, kind="public", channel="promoze", title="Promos", groups=json.dumps(["Ofertas", "VIP"]),
                       start_hour=0, end_hour=24, mode="daily", **kw)
    db.add(s); db.flush()
    return s


def _ready_item(db, source, mid, title, price, original):
    product = Product(original_url=f"https://www.mercadolivre.com.br/p/MLB{900000 + mid}", affiliate_url="x", title=title,
                      price=price, original_price=original, captured_at=datetime.now(timezone.utc))
    db.add(product); db.flush()
    item = TelegramItem(source_id=source.id, message_id=mid, link=product.original_url, product_url=product.original_url,
                        status="capturing")
    db.add(item); db.flush()
    service.queue_item(db, item, product)
    return item, product


def _frozen_clock(monkeypatch, at: datetime) -> dict:
    """Relógio parado em `at` para o serviço do Telegram, a agenda dos grupos e as publicações.
    Mude clock["t"] para andar no tempo."""
    import app.publications.groups as pub_groups
    import app.publications.service as pub_service
    import app.searches.service as search_service
    clock = {"t": at}
    for module in (service, search_service, pub_service, pub_groups):
        monkeypatch.setattr(module, "now", lambda: clock["t"])
    return clock


def test_daily_mode_fills_group_slots_with_best_offer_first(env, monkeypatch):
    client, Session = env
    # Meio-dia (Brasília) de hoje, com o relógio parado: o dia tem horários livres para o teste inteiro.
    # Com o relógio real, depois das 22h sobrava só um horário até a meia-noite e o teste falhava.
    at = datetime.now(BRASILIA).replace(hour=12, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
    clock = _frozen_clock(monkeypatch, at)
    with Session() as db:
        db.add(GroupSchedule(group_name="Ofertas", start_hour=0, end_hour=24, max_per_day=2, gap_minutes=30))
        source = _daily_source(db)
        weak, _ = _ready_item(db, source, 1, "Fraca", 90, 100)       # 10%
        best, best_p = _ready_item(db, source, 2, "Melhor", 50, 100)  # 50%
        mid, mid_p = _ready_item(db, source, 3, "Média", 70, 100)    # 30%
        db.commit()
        assert {weak.status, best.status, mid.status} == {"ready"}       # nada vai para a fila na hora
        assert db.query(Publication).count() == 0

        assert service.dispatch_daily(db, at) == 2                       # um por grupo: a melhor oferta
        db.commit()
        pubs = db.query(Publication).all()
        assert {(p.product_id, p.group_name) for p in pubs} == {(best_p.id, "Ofertas"), (best_p.id, "VIP")}
        assert all(p.approved_at and p.status == "approved" for p in pubs)
        assert best.status == "queued" and "Ofertas" in best.detail

        assert service.dispatch_daily(db, at) == 0                       # próximo horário do grupo ainda não chegou
        clock["t"] = at + timedelta(minutes=25)
        assert service.dispatch_daily(db, clock["t"]) == 1   # 30 min do grupo, criada 10 min antes
        db.commit()
        nxt = db.query(Publication).filter(Publication.product_id == mid_p.id, Publication.group_name == "Ofertas").one()
        assert nxt.status == "scheduled" and service.as_utc(nxt.scheduled_at) >= at + timedelta(minutes=29)
        # VIP (sem agenda: 40 min de intervalo) ainda não abriu horário; a média espera lá.
        assert mid.status == "ready" and "Esperando horário em: VIP" in mid.detail

        # Limite do grupo Ofertas (2 por dia) atingido: a fraca só pode ir para o VIP.
        clock["t"] = at + timedelta(minutes=55)
        service.dispatch_daily(db, clock["t"])
        db.commit()
        assert not db.query(Publication).filter(Publication.product_id == weak.product_id, Publication.group_name == "Ofertas").count()

        overview = client.get("/api/telegram/today").json()
        ofertas = next(r for r in overview if r["group"] == "Ofertas")
        assert ofertas["queued_today"] == 2 and ofertas["max_per_day"] == 2


def test_daily_mode_discards_what_did_not_fit_the_day(env):
    _, Session = env
    with Session() as db:
        source = _daily_source(db)
        item, _ = _ready_item(db, source, 1, "Ontem", 50, 100)
        item.created_at = datetime.now(timezone.utc) - timedelta(days=1, hours=1)
        db.commit()
        assert service.dispatch_daily(db) == 0
        assert item.status == "skipped" and "O dia acabou" in item.detail
        # Canal voltou para "na hora": o que estava pronto entra na fila no ritmo do canal.
        other, _ = _ready_item(db, source, 2, "Hoje", 50, 100)
        source.mode = "instant"
        db.commit()
        service.dispatch_daily(db)
        assert other.status == "queued"


def test_group_queue_overview_respace_pause_and_resume(env):
    client, Session = env
    at = datetime.now(timezone.utc)
    with Session() as db:
        db.add(GroupSchedule(group_name="Ofertas", start_hour=0, end_hour=24, max_per_day=50, gap_minutes=20))
        ids = []
        for n in range(3):
            p = Product(original_url=f"https://www.mercadolivre.com.br/p/MLB80000{n}", affiliate_url="x", title=f"P{n}", price=10,
                        captured_at=at - timedelta(hours=2) if n == 0 else at)
            db.add(p); db.flush()
            pub = Publication(product_id=p.id, group_name="Ofertas", message="m", status="approved", approved_at=at)
            db.add(pub); db.flush()
            ids.append(pub.id)
        db.commit()

    row = next(r for r in client.get("/api/publications/groups").json() if r["group"] == "Ofertas")
    assert row["ready"] == 3 and row["pending"] == 3 and row["stale"] == 1 and row["max_per_day"] == 50

    stale = client.get("/api/publications/groups/stale", params={"group": "Ofertas"}).json()
    assert [s["title"] for s in stale] == ["P0"]

    # Três encavaladas saindo agora: remarca na agenda do grupo (20 min entre elas).
    r = client.post("/api/publications/groups/respace", json={"group": "Ofertas"}).json()
    assert r["moved"] == 3
    with Session() as db:
        times = sorted(service.as_utc(db.get(Publication, i).scheduled_at) for i in ids)
        assert all(b - a >= timedelta(minutes=20) for a, b in zip(times, times[1:]))
        assert {db.get(Publication, i).status for i in ids} == {"scheduled"}

    assert client.post("/api/publications/groups/pause", json={"group": "Ofertas"}).json() == {"paused": 3}
    with Session() as db:
        assert {db.get(Publication, i).status for i in ids} == {"paused"}
        assert groups.is_paused(db, "Ofertas")
        # Oferta copiada não entra em grupo pausado.
        source = TelegramSource(owner_id=1, kind="public", channel="x", groups=json.dumps(["Ofertas"]), start_hour=0, end_hour=24)
        db.add(source); db.flush()
        p = Product(original_url="https://www.mercadolivre.com.br/p/MLB700001", affiliate_url="x", title="Nova", price=5)
        db.add(p); db.flush()
        item = TelegramItem(source_id=source.id, message_id=1, link="a", status="capturing")
        db.add(item); db.flush()
        service.queue_item(db, item, p)
        assert item.status == "skipped" and "grupo pausado" in item.detail
        db.commit()

    r = client.post("/api/publications/groups/resume", json={"group": "Ofertas"}).json()
    assert r["resumed"] == 3
    with Session() as db:
        assert not groups.is_paused(db, "Ofertas")
        assert {db.get(Publication, i).status for i in ids} <= {"approved", "scheduled"}


def test_early_price_check_fails_sold_out_queue(env):
    client, Session = env
    with Session() as db:
        p = Product(original_url="https://www.mercadolivre.com.br/p/MLB600001", affiliate_url="x", title="Some", price=10)
        db.add(p); db.flush()
        pub = Publication(product_id=p.id, group_name="Ofertas", message="m", status="scheduled",
                          scheduled_at=datetime.now(timezone.utc) + timedelta(minutes=10), approved_at=datetime.now(timezone.utc))
        db.add(pub); db.commit()
        pid, pub_id = p.id, pub.id
    ahead = client.get("/api/publications/groups/stale", params={"ahead_minutes": 15}).json()
    assert [a["product_id"] for a in ahead] == [pid]
    r = client.post(f"/api/products/{pid}/browser-data", params={"queue_check": True},
                    json={"title": "Some", "price": 10, "available": False})
    assert r.status_code == 200
    with Session() as db:
        pub = db.get(Publication, pub_id)
        assert pub.status == "failed" and "esgotado" in pub.last_error
