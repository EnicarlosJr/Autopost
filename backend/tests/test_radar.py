"""Radar diário e termômetro de preço."""
from datetime import datetime, timedelta, timezone
from app.models.search import Listing, PricePoint
from app.radar import service
from app.radar.thermometer import measure
from tests.test_publication_flow import env  # noqa: F401  (fixture)
from tests.test_campaign_search import _item, _no_downloads, _setup  # noqa: F401  (fixture)

NOW = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)


def _days(*prices):
    """Uma leitura por dia, terminando hoje."""
    return [(NOW - timedelta(days=len(prices) - 1 - i), p) for i, p in enumerate(prices)]


def test_thermometer_verdicts():
    assert measure(100, None, _days(100, 101), None, NOW).verdict == "short_history"
    low = measure(80, 110, _days(100, 99, 100, 101, 80), NOW - timedelta(days=10), NOW)
    assert low.verdict == "lowest" and round(low.drop_day_pct) == 21 and "Baixou 21% desde ontem" in low.changes
    assert measure(92, None, _days(100, 100, 100, 100, 101, 92, 95, 92), None, NOW).verdict in ("below_avg", "lowest")
    fake = measure(100, 200, _days(100, 101, 100, 99, 100), None, NOW)
    assert fake.verdict == "fake_discount" and "nunca foi visto" in fake.changes[-1]
    normal = measure(100, None, _days(98, 102, 100, 99, 101, 100), None, NOW)
    assert normal.verdict == "normal"
    # Preço no menor valor, mas com "De" inflado: continua "menor preço", avisa do "De" e perde posições.
    low_fake = measure(80, 300, _days(100, 99, 100, 101, 80), None, NOW)
    assert low_fake.verdict == "lowest" and low_fake.fake_from and low_fake.rank(50) < low.rank(50)
    new = measure(50, None, _days(50), NOW - timedelta(hours=2), NOW)
    assert new.is_new and "Novidade no radar" in new.changes
    # A ordem favorece menor preço e queda, e empurra desconto de vitrine para baixo.
    assert low.rank(50) > normal.rank(50) > fake.rank(50)


def test_radar_runs_niches_without_campaign_and_lists_offers(env):
    client, Session = env
    niche, camp = _setup(client)
    r = client.put("/api/radar/settings", json={"enabled": True, "start_hour": 0, "sources": ["search"], "trust": "off"})
    assert r.status_code == 200 and r.json()["enabled"]
    # A extensão pede trabalho: o radar do dia entra na fila sozinho (uma vez por dia) e não pertence a campanha.
    due = client.get("/api/campaign-searches/due").json()
    assert due and due["campaign_id"] is None
    settings = client.get("/api/radar/settings").json()
    assert settings["last_run_date"] and settings["status"]["total"] == 1
    items = [_item(1, "MLB1672"), _item(2, "MLB1672", title="Memória RAM DDR4 8GB", price=150.0, original_price=300.0)]
    assert client.post(f"/api/campaign-searches/{due['id']}/results", json={"items": items}).status_code == 200
    assert client.get("/api/campaign-searches/due").json() is None          # não roda de novo no mesmo dia
    # Histórico: o anúncio 1 custava mais nos dias anteriores, então hoje é o menor preço.
    with Session() as db:
        lid = db.query(Listing).filter(Listing.external_id == "MLB1").one().id
        for days, price in ((6, 260), (5, 250), (4, 255), (3, 240), (1, 245)):
            db.add(PricePoint(listing_id=lid, price=price, seen_at=datetime.now(timezone.utc) - timedelta(days=days)))
        db.commit()
    r = client.get("/api/radar/offers")
    offers = r.json()
    assert r.headers["x-total-count"] == "2" and r.headers["x-radar-date"] == settings["last_run_date"]
    first = offers[0]
    assert first["external_id"] == "MLB1" and first["thermometer"]["verdict"] == "lowest"
    assert first["niches"] == ["Informática"] and first["thermometer"]["drop_day_pct"] > 15
    # Daqui vai para uma campanha pela rota de sempre.
    added = client.post(f"/api/campaigns/{camp['id']}/products", json={"listing_ids": [first["listing_id"]]}).json()
    assert added["added"] == 1
    assert client.post("/api/radar/run").json()["created"] == 1                 # rodar de novo na hora
    assert client.put("/api/radar/settings", json={"sources": []}).status_code == 422


def test_group_niches_search_all_at_once_and_filter_offers(env):
    client, _ = env
    niche, _camp = _setup(client)
    other = client.post("/api/niches", json={"name": "Cozinha", "include_keywords": ["panela"]}).json()
    week = {"start_hour": 8, "end_hour": 22, "max_per_day": 12, "gap_minutes": 40, "repost_days": 7}
    assert client.post("/api/radar/run", json={"group": "Achados da Casa"}).status_code == 422     # grupo sem nichos
    saved = client.put("/api/group-schedules/Achados da Casa", json={**week, "niche_ids": [niche["id"], other["id"]]}).json()
    assert saved["niche_ids"] == [niche["id"], other["id"]]
    # Tela antiga (sem o campo) não apaga os nichos do grupo.
    assert client.put("/api/group-schedules/Achados da Casa", json={**week, "max_per_day": 5}).json()["niche_ids"] == [niche["id"], other["id"]]
    listed = {g["group_name"]: g for g in client.get("/api/group-schedules").json()}
    assert listed["Achados da Casa"]["niche_ids"] == [niche["id"], other["id"]]
    options = {g["name"]: g for g in client.get("/api/campaigns/options").json()["groups"]}
    assert options["Achados da Casa"]["niche_ids"] == [niche["id"], other["id"]]
    client.put("/api/radar/settings", json={"sources": ["search"], "trust": "off"})
    assert client.post("/api/radar/run", json={"group": "Achados da Casa"}).json()["created"] == 2   # um clique, os dois nichos
    due = client.get("/api/campaign-searches/due").json()
    client.post(f"/api/campaign-searches/{due['id']}/results", json={"items": [_item(1, "MLB1672")]})
    assert len(client.get("/api/radar/offers", params={"group": "Achados da Casa"}).json()) == 1
    client.put("/api/group-schedules/Tech", json={**week, "niche_ids": [other["id"]]})
    found = client.get("/api/radar/offers", params={"group": "Tech"}).json()
    assert all("Cozinha" in o["niches"] for o in found)
