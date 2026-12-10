"""Acervo com memória: novidade x cansaço na nota e rodízio das frentes de busca."""
import pytest
import app.searches.service as search_service
from app.models.product import Product
from app.models.publication import Publication
from app.models.search import Listing
from app.searches import ranking
from app.searches.service import front_pages
from tests.test_publication_flow import env  # noqa: F401  (fixture)
from tests.test_campaign_search import _item, _setup


@pytest.fixture(autouse=True)
def _no_downloads(monkeypatch):
    monkeypatch.setattr(search_service, "download_product_image", lambda url, pid: "")


def test_freshness_rewards_new_and_punishes_tired_or_posted():
    assert ranking.freshness(1) == ranking.FRESH_BONUS and ranking.freshness(0) == ranking.FRESH_BONUS
    assert ranking.freshness(3) == 0                                   # voltou poucas vezes: neutro
    assert ranking.freshness(6) < ranking.freshness(4) < 0             # quanto mais volta, mais cansa
    assert ranking.freshness(100) == -ranking.TIRED_MAX                # com teto
    assert ranking.freshness(1, 0) < ranking.freshness(1, 10) < 0      # postado há pouco desce mais
    assert ranking.freshness(3, 20) == 0                               # postado há mais de 14 dias: esquecido
    assert ranking.freshness_label(1) == "Novo" and ranking.freshness_label(5) == "Visto em 5 dias"
    assert ranking.freshness_label(2, 0) == "Na fila ou postado hoje" and ranking.freshness_label(2, 3.5) == "Postado há 3 dias"


def test_keyword_search_rotates_fronts_and_offers_do_not():
    urls = [front_pages("tenis corrida", turn)[0]["url"] for turn in range(5)]
    assert urls[0] == urls[4] == "https://lista.mercadolivre.com.br/tenis-corrida"
    assert len(set(urls)) == 4 and all(u.startswith("https://lista.mercadolivre.com.br/tenis-corrida") for u in urls)
    assert front_pages("tenis corrida", 1)[0]["term"] == "tenis corrida"   # o achado continua com a palavra da busca
    # Ofertas e links do ML já têm o próprio rodízio (ou são exatos): não mudam.
    assert front_pages("ofertas do dia", 1) == front_pages("ofertas do dia", 0)
    link = "https://lista.mercadolivre.com.br/ssd_Desde_49"
    assert front_pages(link, 2) == front_pages(link, 0)


def test_campaign_search_rotates_unless_turned_off(env):
    client, _ = env
    niche, camp = _setup(client)
    body = {"niche_id": niche["id"], "categories": [{"id": "MLB1648", "include_children": True}], "keywords": ["ssd", "memória ram"]}
    first = client.post(f"/api/campaigns/{camp['id']}/searches", json=body).json()
    a = [t["url"] for t in client.get("/api/campaign-searches/due").json()["terms"]]
    client.post(f"/api/campaign-searches/{first['id']}/results", json={"items": []})
    client.post(f"/api/campaigns/{camp['id']}/searches", json=body)
    b = [t["url"] for t in client.get("/api/campaign-searches/due").json()["terms"]]
    assert a != b                                                     # a busca seguinte lê outro pedaço
    off = client.post(f"/api/campaigns/{camp['id']}/searches", json={**body, "filters": {"rotate_fronts": False}}).json()
    client.post(f"/api/campaign-searches/{off['id'] - 1}/results", json={"items": []})
    c = [t["url"] for t in client.get("/api/campaign-searches/due").json()["terms"]]
    assert c == ["https://lista.mercadolivre.com.br/ssd", "https://lista.mercadolivre.com.br/mem%C3%B3ria-ram"]


def test_new_listings_come_first_and_posted_ones_last(env):
    client, Session = env
    niche, camp = _setup(client)
    cid = camp["id"]
    s = client.post(f"/api/campaigns/{cid}/searches", json={"niche_id": niche["id"], "keywords": ["ssd"],
                    "categories": [{"id": "MLB1648", "include_children": True}]}).json()
    client.get("/api/campaign-searches/due")
    titles = {11: "SSD Kingston 480gb", 12: "Memória RAM Corsair 8gb", 13: "Pendrive Sandisk 64gb"}
    items = [_item(n, "MLB1672", title=t) for n, t in titles.items()]
    with Session() as db:          # o 12 já apareceu em 6 dias; o 13 está na fila de um grupo
        for n, days in ((12, 6), (13, 1)):
            db.add(Listing(external_id=f"MLB{n}", url=f"https://produto.mercadolivre.com.br/MLB-{n}", title=titles[n], seen_days=days))
        db.add(Product(original_url="https://produto.mercadolivre.com.br/MLB-13", affiliate_url="https://meli.la/13", title=titles[13]))
        db.flush()
        pid = db.query(Product).filter_by(original_url="https://produto.mercadolivre.com.br/MLB-13").one().id
        db.add(Publication(product_id=pid, group_name="Outro grupo", message="x", status="scheduled"))
        db.commit()
    client.post(f"/api/campaign-searches/{s['id']}/results", json={"items": items})
    # Ler de novo no mesmo dia não conta outro dia.
    client.post(f"/api/campaign-searches/{s['id']}/results", json={"items": items})
    results = client.get(f"/api/campaigns/{cid}/searches/{s['id']}/results").json()
    assert [r["external_id"] for r in results] == ["MLB11", "MLB12", "MLB13"]
    info = {r["external_id"]: (r["seen_days"], r["freshness"]) for r in results}
    assert info == {"MLB11": (1, "Novo"), "MLB12": (7, "Visto em 7 dias"), "MLB13": (2, "Na fila ou postado hoje")}
    best = client.post(f"/api/campaigns/{cid}/searches/{s['id']}/best", json={"count": 1}).json()
    assert best["listing_ids"] == [results[0]["listing_id"]]
