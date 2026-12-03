"""Shopee nas ofertas copiadas: link limpo do produto, o SEU link curto pela API oficial, preço conferido pelo servidor."""
import json
from datetime import datetime, timedelta, timezone
import pytest
from app.models.product import Product
from app.models.publication import Publication
from app.models.telegram import TelegramItem, TelegramSource
from app.stores import shopee
from app.stores import service as stores
from app.telegram import service
from app.telegram.parsing import Message, links_in
from tests.test_publication_flow import env  # noqa: F401  (fixture)


def test_links_and_clean_url():
    assert shopee.product_url("https://shopee.com.br/Fone-Bluetooth-i.123456.987654321?sp_atk=x&smtt=0.0.9") == \
        "https://shopee.com.br/product/123456/987654321"
    assert shopee.product_url("https://shopee.com.br/product/123456/987654321?af_sub=fulano") == "https://shopee.com.br/product/123456/987654321"
    assert shopee.product_url("https://shopee.com.br/loja_ze/123456/987654321") == "https://shopee.com.br/product/123456/987654321"
    redir = "https://shopee.com.br/universal-link?redir=https%3A%2F%2Fshopee.com.br%2FFone-i.123456.987654321%3Futm%3Dx"
    assert shopee.product_url(redir) == "https://shopee.com.br/product/123456/987654321"
    assert shopee.product_url("https://shopee.com.br/flash_sale") is None
    assert shopee.product_url("https://s.shopee.com.br/AbC123") is None and shopee.is_short("https://s.shopee.com.br/AbC123")
    assert shopee.is_shopee("https://shope.ee/xyz") and not shopee.is_shopee("https://www.mercadolivre.com.br/p/MLB1")
    hops = {"https://s.shopee.com.br/AbC123": "https://shopee.com.br/Fone-i.123456.987654321?af_id=OUTRO"}
    assert service.resolve_shopee("https://s.shopee.com.br/AbC123", lambda u: shopee.product_url(hops[u])) == \
        "https://shopee.com.br/product/123456/987654321"


def test_offer_parsing_and_signature():
    offer = shopee.parse_offer({"productName": "Fone Bluetooth", "price": "45.90", "priceDiscountRate": 40,
                                "imageUrl": "https://cf.shopee.com.br/file/x", "shopName": "Loja Zé", "ratingStar": "4.8", "sales": 1200})
    assert offer.price == 45.9 and offer.original_price == 76.5 and offer.store == "Loja Zé" and offer.sales == 1200
    assert shopee.parse_offer({"productName": "X", "price": "10"}).original_price is None      # sem desconto informado
    assert shopee.parse_offer(None).available is False
    assert shopee.signature("1", "s", 100, "{}") == __import__("hashlib").sha256(b"1100{}s").hexdigest()


class FakeShopee:
    """Responde como a Open API: productOfferV2 e generateShortLink."""
    def __init__(self, price="45.90", nodes=True):
        self.price, self.nodes, self.calls = price, nodes, []

    def __call__(self, url, data, headers, timeout):
        self.calls.append(json.loads(data)["query"])
        assert headers["Authorization"].startswith("SHA256 Credential=APP1, Timestamp=")
        query = self.calls[-1]
        if "generateShortLink" in query:
            body = {"data": {"generateShortLink": {"shortLink": "https://s.shopee.com.br/MEU123"}}}
        else:
            nodes = [{"itemId": 987654321, "shopId": 123456, "productName": "Fone Bluetooth", "price": self.price,
                      "priceDiscountRate": 40, "imageUrl": "", "shopName": "Loja Zé"}] if self.nodes else []
            body = {"data": {"productOfferV2": {"nodes": nodes}}}
        return type("R", (), {"status_code": 200, "json": lambda self: body})()


def test_api_errors_are_explained(monkeypatch):
    monkeypatch.delenv("SHOPEE_APP_ID", raising=False)
    with pytest.raises(shopee.ShopeeError, match="SHOPEE_APP_ID"):
        shopee.call("{x}")
    monkeypatch.setenv("SHOPEE_APP_ID", "APP1"); monkeypatch.setenv("SHOPEE_APP_SECRET", "S")
    bad = lambda *a, **k: type("R", (), {"status_code": 200, "json": lambda self: {"errors": [{"message": "Invalid Signature",
                                                                                                "extensions": {"code": 10020}}]}})()
    with pytest.raises(shopee.ShopeeError, match="Invalid Signature"):
        shopee.call("{x}", bad)


def test_copied_shopee_offer_gets_my_link_and_price_check(env, monkeypatch):
    client, Session = env
    fake = FakeShopee()
    monkeypatch.setenv("SHOPEE_APP_ID", "APP1"); monkeypatch.setenv("SHOPEE_APP_SECRET", "S")
    monkeypatch.setattr(shopee.requests, "post", fake)
    monkeypatch.setattr(service, "follow_shopee", lambda url: "https://shopee.com.br/product/123456/987654321")
    with Session() as db:
        source = TelegramSource(owner_id=1, kind="public", channel="promoze", title="Promos", groups=json.dumps(["Ofertas"]),
                                start_hour=0, end_hour=24, last_message_id=1)
        db.add(source); db.commit()
        msg = "Fone por R$ 45 https://s.shopee.com.br/AbC123 e https://amzn.to/x"
        service.poll_source(db, source, reader=lambda *a: ([Message(2, msg, links_in(msg))], ""), follow=lambda u: [])
        db.commit()
        item = db.query(TelegramItem).filter(TelegramItem.product_url.startswith("https://shopee")).one()
        assert item.status == "waiting" and item.product_url == "https://shopee.com.br/product/123456/987654321"
        assert service.next_due(db, 1) is None                       # a extensão não abre a Shopee
        assert service.process_shopee(db) == 1
        db.commit()
        product = db.get(Product, item.product_id)
        assert product.affiliate_url == "https://s.shopee.com.br/MEU123" and product.marketplace == "Shopee"
        assert product.price == 45.9 and product.data_source == "shopee_api"
        pub = db.query(Publication).one()
        assert item.status == "queued" and "https://s.shopee.com.br/MEU123" in pub.message and "AbC123" not in pub.message
        # Preço velho na hora do envio: o servidor confere pela API e a reserva sai sem a extensão.
        product.captured_at = datetime.now(timezone.utc) - timedelta(hours=1)
        pub.status, pub.scheduled_at = "approved", None
        db.commit()
        pub_id, product_id = pub.id, product.id
    fake.price = "39.90"
    r = client.post(f"/api/publications/{pub_id}/claim")
    assert r.status_code == 200, r.text
    with Session() as db:
        assert db.get(Product, product_id).price == 39.9
        assert sum("generateShortLink" in q for q in fake.calls) == 1          # o link é gerado uma vez só
        # Saiu do programa (ou esgotou): a conferência antecipada manda para Falhas.
        p = db.get(Product, product_id)
        p.captured_at = datetime.now(timezone.utc) - timedelta(hours=1)
        db.add(Publication(product_id=product_id, group_name="VIP", message="m", status="approved",
                           approved_at=datetime.now(timezone.utc)))
        db.commit()
        fake.nodes = False
        assert stores.refresh_upcoming(db) == 1
        db.commit()
        failed = db.query(Publication).filter(Publication.group_name == "VIP").one()
        assert failed.status == "failed" and "na Shopee" in failed.last_error


def test_shopee_without_keys_is_skipped_with_reason(env, monkeypatch):
    _, Session = env
    monkeypatch.delenv("SHOPEE_APP_ID", raising=False)
    with Session() as db:
        source = TelegramSource(owner_id=1, kind="public", channel="p", title="P", groups=json.dumps(["Ofertas"]),
                                start_hour=0, end_hour=24, last_message_id=1)
        db.add(source); db.commit()
        msg = "Oferta https://shopee.com.br/Fone-i.123456.987654321"
        service.poll_source(db, source, reader=lambda *a: ([Message(2, msg, links_in(msg))], ""), follow=lambda u: [])
        item = db.query(TelegramItem).one()
        assert item.status == "skipped" and "SHOPEE_APP_ID" in item.detail


def test_store_status_never_shows_keys(env, monkeypatch):
    client, _ = env
    monkeypatch.setenv("SHOPEE_APP_ID", "APP1"); monkeypatch.setenv("SHOPEE_APP_SECRET", "SEGREDO")
    r = client.get("/api/stores")
    assert r.json()["shopee"] == {"configured": True} and "SEGREDO" not in r.text
    monkeypatch.setattr(shopee.requests, "post", lambda *a, **k: type("R", (), {"status_code": 200, "json": lambda self: {
        "data": {"productOfferV2": {"nodes": [{"productName": "Fone"}]}}}})())
    assert client.post("/api/stores/shopee/test").json() == {"ok": True, "sample": "Fone"}
