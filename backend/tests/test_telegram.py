"""Telegram como fonte: leitura do canal, link do produto sem o afiliado de lá, ritmo e agenda no WhatsApp."""
import json
import random
from datetime import datetime, timedelta, timezone
from app.models.product import Product
from app.models.publication import Publication
from app.models.telegram import TelegramItem, TelegramSource
from app.telegram import service
from app.telegram.parsing import Message, blocked_word, channel_username, links_in, ml_product_url, parse_public_page
from tests.test_publication_flow import env  # noqa: F401  (fixture)

PAGE = """
<div class="tgme_channel_info_header_title"><span>Promos do Zé</span></div>
<div class="tgme_widget_message_wrap"><div class="tgme_widget_message" data-post="promoze/101">
  <div class="tgme_widget_message_text js-message_text">🔥 Air Fryer Mondial<br/>De R$ 499 por R$ 299<br/>
  <a href="https://meli.la/2AbCdEf">https://meli.la/2AbCdEf</a></div>
  <a class="tgme_widget_message_date"><time datetime="2026-12-02T13:00:00+00:00"></time></a>
</div></div>
<div class="tgme_widget_message_wrap"><div class="tgme_widget_message" data-post="promoze/102">
  <div class="tgme_widget_message_text">Cafeteira <a href="https://www.mercadolivre.com.br/cafeteira/p/MLB123456?matt_tool=99&amp;matt_word=ze">compre</a></div>
  <a class="tgme_widget_message_inline_button" href="https://amzn.to/xyz">Amazon</a>
</div></div>
"""


def test_parse_public_page_and_links():
    msgs = parse_public_page(PAGE)
    assert [m.id for m in msgs] == [101, 102]
    assert "Air Fryer Mondial\nDe R$ 499" in msgs[0].text and msgs[0].links == ["https://meli.la/2AbCdEf"]
    assert msgs[0].posted_at == datetime(2026, 12, 2, 13, tzinfo=timezone.utc)
    assert msgs[1].links[0].startswith("https://www.mercadolivre.com.br/cafeteira/p/MLB123456") and "https://amzn.to/xyz" in msgs[1].links
    assert links_in("veja https://meli.la/abc. e https://meli.la/abc") == ["https://meli.la/abc"]
    assert channel_username("https://t.me/s/promoze") == channel_username("@promoze") == "promoze"
    assert channel_username("https://t.me/+AbcInvite") is None


def test_product_url_drops_other_affiliate():
    assert ml_product_url("https://www.mercadolivre.com.br/x/p/MLB123456?matt_tool=1&matt_word=ze") == "https://www.mercadolivre.com.br/p/MLB123456"
    assert ml_product_url("https://produto.mercadolivre.com.br/MLB-3344556677-cafeteira-_JM?matt_tool=1") == "https://produto.mercadolivre.com.br/MLB-3344556677"
    assert ml_product_url("https://www.mercadolivre.com.br/up/MLBU1234567?x=1") == "https://www.mercadolivre.com.br/up/MLBU1234567"
    assert ml_product_url("https://mercadolivre.com/sec/1abc") is None
    assert ml_product_url("https://lista.mercadolivre.com.br/cafeteira") is None
    assert ml_product_url("https://amazon.com.br/dp/MLB123456") is None


def test_resolve_link_follows_shorteners():
    hops = {"https://bit.ly/x": ["https://meli.la/abc", "https://www.mercadolivre.com.br/a/p/MLB999999?matt_word=ze"]}
    follow = lambda url: hops.get(url, [])
    assert service.resolve_link("https://bit.ly/x", follow) == ("https://www.mercadolivre.com.br/p/MLB999999",) * 2
    # Encurtado do ML que o servidor não conseguiu seguir: a extensão abre no Chrome.
    assert service.resolve_link("https://meli.la/zzz", follow) == ("", "https://meli.la/zzz")
    assert service.resolve_link("https://amzn.to/xyz", follow) is None
    assert service.resolve_link("https://bit.ly/nada", follow) is None
    # meli.la de verdade leva à página /social/ do afiliado: o servidor não acha o produto, a extensão abre no Chrome.
    social = {"https://meli.la/2Lb": ["https://www.mercadolivre.com.br/social/fulano?matt_word=x&ref=abc"]}
    assert service.resolve_link("https://meli.la/2Lb", lambda u: social.get(u, [])) == ("", "https://meli.la/2Lb")


def test_blocked_words():
    assert blocked_word("Relógio RÉPLICA premium", "réplica\nusado") == "réplica"
    assert blocked_word("Relógio original", "réplica") is None


def _source(Session, **kw):
    with Session() as db:
        s = TelegramSource(owner_id=1, kind="public", channel="promoze", title="Promos", groups=json.dumps(["Ofertas", "VIP"]),
                           start_hour=0, end_hour=24, **kw)
        db.add(s); db.commit()
        return s.id


def test_plan_time_respects_limits_gap_and_window():
    s = TelegramSource(max_per_day=2, gap_minutes=15, start_hour=8, end_hour=22)
    at = datetime(2026, 12, 2, 15, 0, tzinfo=timezone.utc)                       # 12h em Brasília
    assert service.plan_time(s, 0, None, at) == at
    later = service.plan_time(s, 1, at - timedelta(minutes=5), at, random.Random(1))
    assert timedelta(minutes=10) <= later - at <= timedelta(minutes=15)
    assert "Limite de 2" in service.plan_time(s, 2, None, at)
    assert "a partir das 8h" in service.plan_time(s, 0, None, datetime(2026, 12, 2, 9, tzinfo=timezone.utc))   # 6h
    assert "até as 22h" in service.plan_time(s, 1, datetime(2026, 12, 2, 0, 55, tzinfo=timezone.utc),
                                             datetime(2026, 12, 2, 0, 50, tzinfo=timezone.utc))


def test_poll_capture_and_queue_in_groups(env, monkeypatch):
    client, Session = env
    sid = _source(Session, block_words="réplica")
    M = lambda mid, text: Message(mid, text, links_in(text))
    pages = [[M(100, "antiga https://meli.la/old")],
             [M(100, "antiga https://meli.la/old"), M(101, "Air fryer https://meli.la/abc"),
              M(102, "Relógio réplica https://www.mercadolivre.com.br/x/p/MLB555555"), M(103, "sem link"),
              M(104, "Na Amazon https://amzn.to/abc")]]
    reader = lambda db, source, min_id: (pages.pop(0), "Promos do Zé")
    follow = lambda url: []
    with Session() as db:
        s = db.get(TelegramSource, sid)
        assert service.poll_source(db, s, reader=reader, follow=follow) == 0 and s.last_message_id == 100   # só marca onde parou
        assert service.poll_source(db, s, reader=reader, follow=follow) == 1 and s.title == "Promos do Zé"
        assert s.last_result == "4 mensagem(ns) nova(s), 3 com link, 1 oferta(s) do Mercado Livre"
        db.commit()
    items = client.get("/api/telegram/items").json()
    assert {i["status"] for i in items} == {"waiting", "skipped"}
    assert {i["detail"] for i in items if i["status"] == "skipped"} == {
        'Palavra bloqueada: "réplica"', "Sem link do Mercado Livre (só ofertas do Mercado Livre são copiadas)"}
    # A extensão pega o link, abre no Chrome (o meli.la de lá leva ao produto) e devolve a leitura.
    due = client.get("/api/telegram/due").json()
    assert due["url"] == "https://meli.la/abc" and due["product_url"] == ""
    assert client.get("/api/telegram/due").json() is None
    r = client.post(f"/api/telegram/items/{due['id']}/capture", json={
        "title": "Air Fryer Mondial 4L", "price": 299.0, "original_price": 499.0,
        "page_url": "https://www.mercadolivre.com.br/air-fryer/p/MLB777777?matt_tool=123&matt_word=ze",
        "affiliate_link": "https://meli.la/abc"})
    assert r.status_code == 200 and r.json()["status"] == "queued", r.json()
    with Session() as db:
        product = db.get(Product, r.json()["product_id"])
        assert product.original_url == "https://www.mercadolivre.com.br/p/MLB777777"
        assert "meli.la" not in product.affiliate_url and "matt_word" not in product.affiliate_url   # nunca o link de lá
        pubs = db.query(Publication).filter(Publication.product_id == product.id).all()
        assert sorted(p.group_name for p in pubs) == ["Ofertas", "VIP"]
        assert all(p.approved_at and p.status in ("approved", "scheduled") for p in pubs)
        assert "Air Fryer Mondial 4L" in pubs[0].message and "réplica" not in pubs[0].message   # texto do SEU modelo
    # O mesmo produto chega de novo: não duplica no grupo.
    with Session() as db:
        item = TelegramItem(source_id=sid, message_id=200, link="https://www.mercadolivre.com.br/p/MLB777777",
                            product_url="https://www.mercadolivre.com.br/p/MLB777777", status="waiting")
        db.add(item); db.commit()
        db.query(Product).filter(Product.id == r.json()["product_id"]).update({"captured_at": datetime.now(timezone.utc)})
        db.commit()
        assert service._queue_if_ready(db, item) and item.status == "skipped" and "já está na fila" in item.detail


def test_gap_between_offers_of_same_channel(env):
    client, Session = env
    sid = _source(Session, gap_minutes=20)
    with Session() as db:
        p1 = Product(original_url="https://www.mercadolivre.com.br/p/MLB100001", affiliate_url="x", title="Um", price=10)
        p2 = Product(original_url="https://www.mercadolivre.com.br/p/MLB100002", affiliate_url="x", title="Dois", price=10)
        db.add_all([p1, p2]); db.commit()
        i1 = TelegramItem(source_id=sid, message_id=1, link="a", status="capturing")
        i2 = TelegramItem(source_id=sid, message_id=2, link="b", status="capturing")
        db.add_all([i1, i2]); db.commit()
        service.queue_item(db, i1, p1, random.Random(3)); db.commit()
        service.queue_item(db, i2, p2, random.Random(3)); db.commit()
        first = db.query(Publication).filter(Publication.product_id == p1.id, Publication.group_name == "Ofertas").one()
        second = db.query(Publication).filter(Publication.product_id == p2.id, Publication.group_name == "Ofertas").one()
        assert first.scheduled_at is None and first.status == "approved"
        assert second.status == "scheduled"
        gap = service.as_utc(second.scheduled_at) - service.as_utc(first.created_at)
        assert timedelta(minutes=19) < gap < timedelta(minutes=28)


def test_failures_retry_and_sources_api(env, monkeypatch):
    client, Session = env
    monkeypatch.setattr(service, "fetch_public", lambda name: ([Message(50, "oi")], "Canal Teste"))
    r = client.post("/api/telegram/sources", json={"channel": "https://t.me/s/canalteste", "groups": ["Ofertas", "Ofertas"]})
    assert r.status_code == 201 and r.json()["channel"] == "canalteste" and r.json()["groups"] == ["Ofertas"]
    assert r.json()["title"] == "Canal Teste"
    assert client.post("/api/telegram/sources", json={"channel": "@canalteste"}).status_code == 409
    assert client.post("/api/telegram/sources", json={"channel": "x", "start_hour": 10, "end_hour": 9}).status_code == 422
    sid = r.json()["id"]
    with Session() as db:
        db.add(TelegramItem(source_id=sid, message_id=51, link="https://meli.la/q")); db.commit()
    due = client.get("/api/telegram/due").json()
    for attempt in range(3):
        assert client.post(f"/api/telegram/items/{due['id']}/failed", json={"error": "página lenta"}).status_code == 200
        due = client.get("/api/telegram/due").json() if attempt < 2 else None
    item = client.get("/api/telegram/items?status=failed").json()[0]
    assert item["attempts"] == 3 and item["detail"] == "página lenta"
    assert client.post("/api/telegram/items/retry", json={"ids": [item["id"]]}).json() == {"updated": 1}
    assert client.get("/api/telegram/due").json()["id"] == item["id"]
    assert client.get("/api/telegram/sources").json()[0]["last_24h"] == {"capturing": 1}
    assert client.get("/api/telegram/account").json()["status"] == "none"
    assert client.delete(f"/api/telegram/sources/{sid}").status_code == 204
    assert client.get("/api/telegram/items").json() == []


def test_whatsapp_time_formats():
    assert service.whatsapp_time("14:32, 02/12/2026") == datetime(2026, 12, 2, 17, 32, tzinfo=timezone.utc)
    assert service.whatsapp_time("[2:32 PM, 12/2/2026] ") == datetime(2026, 12, 2, 17, 32, tzinfo=timezone.utc)
    assert service.whatsapp_time("ontem") is None


def test_whatsapp_group_as_source(env):
    client, Session = env
    r = client.post("/api/telegram/sources", json={"kind": "whatsapp", "channel": " Promoções  da Ana ", "groups": ["Ofertas"],
                                                   "start_hour": 0, "end_hour": 24})
    assert r.status_code == 201 and r.json()["channel"] == "Promoções da Ana"
    sid = r.json()["id"]
    bad = client.post("/api/telegram/sources", json={"kind": "whatsapp", "channel": "Ofertas", "groups": ["ofertas"]})
    assert bad.status_code == 422                                  # não copia um grupo para ele mesmo
    # A extensão pede um grupo para ler; logo depois não há outro (lido no máximo a cada 5 min).
    due = client.get("/api/telegram/whatsapp/due").json()
    assert due == {"id": sid, "group": "Promoções da Ana"} and client.get("/api/telegram/whatsapp/due").json() is None
    stamp = lambda dt: dt.astimezone(service.TZ).strftime("%H:%M, %d/%m/%Y")
    now = datetime.now(timezone.utc)
    with Session() as db:
        db.query(TelegramSource).filter(TelegramSource.id == sid).update({"created_at": now - timedelta(hours=1)}); db.commit()
    msgs = [{"id": "false_1@g.us_A", "text": "velha https://www.mercadolivre.com.br/p/MLB100100", "stamp": stamp(now - timedelta(hours=2))},
            {"id": "false_1@g.us_B", "text": "Fone bluetooth 🔥", "links": ["https://www.mercadolivre.com.br/fone/p/MLB200200?matt_word=ana"],
             "stamp": stamp(now)},
            {"id": "false_1@g.us_C", "text": "sem link", "stamp": stamp(now)}]
    msgs.append({"id": "false_1@g.us_D", "text": "hora estranha", "stamp": "ontem"})
    summary = "4 mensagem(ns) lida(s), 2 nova(s), 1 com link, 1 oferta(s) do Mercado Livre. 1 sem horário reconhecido"
    assert client.post(f"/api/telegram/sources/{sid}/messages", json={"messages": msgs}).json() == {"created": 1, "ok": True, "result": summary}
    row = client.get("/api/telegram/sources").json()[0]
    assert row["last_result"] == summary and row["read_log"][0]["text"] == summary and row["late_minutes"] is None
    # Lida de novo (mesmas mensagens na tela): não duplica.
    assert client.post(f"/api/telegram/sources/{sid}/messages", json={"messages": msgs}).json()["created"] == 0
    item = client.get("/api/telegram/items").json()[0]
    assert item["product_url"] == "https://www.mercadolivre.com.br/p/MLB200200" and item["status"] == "waiting"
    # Erro na leitura fica no canal; "Ler agora" libera uma nova leitura.
    client.post(f"/api/telegram/sources/{sid}/messages", json={"error": "Não encontrei a conversa"})
    row = client.get("/api/telegram/sources").json()[0]
    assert row["last_error"] == "Não encontrei a conversa" and [e["ok"] for e in row["read_log"]] == [False, True, True]
    assert client.post(f"/api/telegram/sources/{sid}/check").json()["waiting_extension"]
    assert client.get("/api/telegram/whatsapp/due").json()["id"] == sid
    # "Ler agora" pelo painel: a extensão pede este grupo e lê já, mesmo lido há pouco.
    assert client.get(f"/api/telegram/whatsapp/due?source={sid}").json()["id"] == sid


def test_whatsapp_photo_caption_has_only_the_hour():
    """Foto com legenda: o WhatsApp Web mostra só a hora do balão. Vale hoje (ou ontem, se a hora ainda não chegou)."""
    at = datetime(2026, 12, 2, 18, 0, tzinfo=timezone.utc)                       # 15:00 em Brasília
    assert service.whatsapp_time("14:32", at) == datetime(2026, 12, 2, 17, 32, tzinfo=timezone.utc)
    assert service.whatsapp_time("2:32 PM", at) == datetime(2026, 12, 2, 17, 32, tzinfo=timezone.utc)
    assert service.whatsapp_time("23:50", at) == datetime(2026, 12, 2, 2, 50, tzinfo=timezone.utc)   # ontem, 23:50
    assert service.whatsapp_time("25:00", at) is None


def test_ml_links_without_https_and_redirect_pages():
    from app.telegram.parsing import links_in, page_redirect
    assert links_in("🔥 Air fryer\nmeli.la/2AbC\nOutro: mercadolivre.com/sec/1xY.") == ["https://meli.la/2AbC", "https://mercadolivre.com/sec/1xY"]
    assert links_in("https://meli.la/x e email@meli.la/y") == ["https://meli.la/x"]
    assert page_redirect('<meta http-equiv="refresh" content="0; url=https://meli.la/abc">') == "https://meli.la/abc"
    assert page_redirect('<script>window.location.replace("https://mercadolivre.com/sec/xx")</script>') == "https://mercadolivre.com/sec/xx"
    assert page_redirect('<a href="https://produto.mercadolivre.com.br/MLB-123">ver</a>') == "https://produto.mercadolivre.com.br/MLB-123"
    assert page_redirect("<p>nada</p>") is None


FIXTURES = __import__("pathlib").Path(__file__).parent / "fixtures"


def test_featured_product_on_affiliate_social_page():
    """meli.la de produto leva à página /social/ do afiliado: o produto é o card em destaque (página real, recortada)."""
    from app.telegram.parsing import featured_product, is_social
    page = (FIXTURES / "ml_social_featured.html").read_text(encoding="utf-8")
    assert featured_product(page) == "https://www.mercadolivre.com.br/p/MLB15490393"      # Espremedor Mondial E-01
    # Vitrine inteira do afiliado (sem produto compartilhado): não adivinha.
    assert featured_product((FIXTURES / "ml_social_lists.html").read_text(encoding="utf-8")) is None
    assert is_social("https://www.mercadolivre.com.br/social/fulano?ref=abc") and not is_social("https://www.mercadolivre.com.br/p/MLB1")
    hops = {"https://meli.la/1Rp": ["https://www.mercadolivre.com.br/social/promotop?matt_word=x&ref=abc"]}
    social = lambda url: featured_product(page) if "/social/" in url else None
    assert service.resolve_link("https://meli.la/1Rp", lambda u: hops.get(u, []), social) == (
        "https://www.mercadolivre.com.br/p/MLB15490393",) * 2
    # Vitrine: continua indo para o Chrome.
    assert service.resolve_link("https://meli.la/1Rp", lambda u: hops.get(u, []), lambda url: None) == ("", "https://meli.la/1Rp")


def test_capture_on_social_page_finds_product_and_reads_again(env):
    client, Session = env
    sid = _source(Session)
    with Session() as db:
        item = TelegramItem(source_id=sid, message_id=9, link="https://meli.la/x", status="capturing", attempts=1)
        db.add(item); db.commit()

        class Data:
            page_url = "https://www.mercadolivre.com.br/social/promotop?ref=abc"
            canonical_url = ""
        service.apply_capture(db, item, Data(), social=lambda url: "https://www.mercadolivre.com.br/p/MLB15490393")
        assert item.status == "waiting" and item.link == item.product_url == "https://www.mercadolivre.com.br/p/MLB15490393"
        assert item.attempts == 0
        # Sem produto em destaque (vitrine): fica de fora, com o endereço completo para conferir.
        other = TelegramItem(source_id=sid, message_id=10, link="https://meli.la/y", status="capturing", attempts=1)
        db.add(other); db.commit()
        service.apply_capture(db, other, Data(), social=lambda url: None)
        assert other.status == "skipped" and other.detail.startswith("O link abriu a vitrine do afiliado")
        assert "ref=abc" in other.detail


def test_follow_redirects_through_page_redirect(monkeypatch):
    """Encurtador que redireciona pela página (200 + meta refresh) também chega ao Mercado Livre."""
    class R:
        def __init__(self, status, location="", html="", ctype="text/html"):
            self.status_code, self.headers, self.text = status, {"location": location, "content-type": ctype}, html
        def close(self):
            pass
    pages = {"https://promo.link/a": R(200, html='<meta http-equiv="refresh" content="0;url=https://meli.la/abc">'),
             "https://meli.la/abc": R(302, "https://www.mercadolivre.com.br/x/p/MLB555555?matt_word=ze")}
    monkeypatch.setattr(service.requests, "get", lambda url, **kw: pages[url])
    assert service.follow_redirects("https://promo.link/a") == ["https://meli.la/abc", "https://www.mercadolivre.com.br/x/p/MLB555555?matt_word=ze"]
    assert service.resolve_link("https://promo.link/a") == ("https://www.mercadolivre.com.br/p/MLB555555",) * 2


def test_distribution_by_group_with_its_messages(env):
    client, Session = env
    with Session() as db:
        a = TelegramSource(owner_id=1, kind="public", channel="canala", title="Canal A", groups='["Ofertas", "VIP"]', mode="instant")
        b = TelegramSource(owner_id=1, kind="public", channel="canalb", title="Canal B", groups='["VIP"]', mode="daily")
        db.add_all([a, b]); db.flush()
        product = Product(original_url="https://www.mercadolivre.com.br/p/MLB1", affiliate_url="https://meli.la/1", marketplace="mercadolivre",
                          title="Fone", status="processed")
        db.add(product); db.flush()
        pub = Publication(product_id=product.id, message="Fone", group_name="VIP", status="approved")
        db.add(pub); db.flush()
        db.add_all([TelegramItem(source_id=a.id, message_id=1, link="https://meli.la/1", status="queued", product_id=product.id,
                                 publication_ids=json.dumps([pub.id])),
                    TelegramItem(source_id=b.id, message_id=2, link="https://meli.la/2", status="skipped", detail="Sem link do Mercado Livre")])
        db.commit()
    overview = {r["group"]: r for r in client.get("/api/telegram/today").json()}
    assert set(overview) == {"Ofertas", "VIP"}                          # canais "na hora" também aparecem
    assert overview["VIP"]["received"] == 2 and overview["VIP"]["queued_today"] == 1 and overview["VIP"]["skipped"] == 1
    assert overview["Ofertas"]["received"] == 1 and overview["Ofertas"]["queued_today"] == 0
    assert [s["title"] for s in overview["VIP"]["sources"]] == ["Canal A", "Canal B"]
    vip = client.get("/api/telegram/items?group=vip&today=true")
    assert vip.headers["X-Total-Count"] == "2"
    sent = next(i for i in vip.json() if i["status"] == "queued")["sent_to"]
    assert sent[0]["group"] == "VIP" and sent[0]["status"] == "approved"
    assert client.get("/api/telegram/items?group=Ofertas").headers["X-Total-Count"] == "1"
