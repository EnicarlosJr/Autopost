"""Amazon nas ofertas copiadas (sem a API): link com a SUA tag de Associados e o horário em que o preço foi visto."""
import json
from datetime import datetime, timezone
from app.models.product import Product
from app.models.publication import Publication
from app.models.telegram import TelegramSource
from app.stores import amazon
from app.telegram import service
from app.telegram.parsing import Message, links_in
from tests.test_publication_flow import env  # noqa: F401  (fixture)


def test_links_tag_and_stamp(monkeypatch):
    assert amazon.product_url("https://www.amazon.com.br/Fone-JBL/dp/B0ABCD1234/ref=sr_1_1?tag=outro-20&th=1") == \
        "https://www.amazon.com.br/dp/B0ABCD1234"
    assert amazon.product_url("https://www.amazon.com.br/gp/product/b0abcd1234?psc=1") == "https://www.amazon.com.br/dp/B0ABCD1234"
    assert amazon.product_url("https://www.amazon.com.br/gp/aw/d/B0ABCD1234") == "https://www.amazon.com.br/dp/B0ABCD1234"
    assert amazon.product_url("https://www.amazon.com.br/s?k=fone") is None
    assert amazon.product_url("https://amzn.to/3xyz") is None and amazon.is_amazon("https://amzn.to/3xyz")
    monkeypatch.setenv("AMAZON_TAG", "nao é tag")
    assert not amazon.configured() and amazon.affiliate_link("https://www.amazon.com.br/dp/B0ABCD1234") == ""
    monkeypatch.setenv("AMAZON_TAG", "base92-20")
    link = amazon.affiliate_link("https://www.amazon.com.br/x/dp/B0ABCD1234?tag=outro-20")
    assert link == "https://www.amazon.com.br/dp/B0ABCD1234?tag=base92-20" and amazon.is_affiliate_link(link)
    assert not amazon.is_affiliate_link("https://www.amazon.com.br/dp/B0ABCD1234?tag=outro-20")
    stamp = amazon.price_stamp(datetime(2026, 12, 3, 17, 5, tzinfo=timezone.utc))
    assert stamp == "Preço e disponibilidade de 03/12 às 14:05 (Brasília), sujeitos a alteração."


def test_copied_amazon_offer_uses_my_tag_and_price_time(env, monkeypatch):
    client, Session = env
    monkeypatch.setenv("AMAZON_TAG", "base92-20")
    monkeypatch.setattr(service, "follow_amazon", lambda url: "https://www.amazon.com.br/dp/B0ABCD1234")
    with Session() as db:
        source = TelegramSource(owner_id=1, kind="public", channel="promoze", title="Promos", groups=json.dumps(["Ofertas"]),
                                start_hour=0, end_hour=24, last_message_id=1)
        db.add(source); db.commit()
        msg = "Fone JBL https://amzn.to/3xyz"
        service.poll_source(db, source, reader=lambda *a: ([Message(2, msg, links_in(msg))], ""), follow=lambda u: [])
        db.commit()
    # A extensão lê o preço no Chrome, como no Mercado Livre.
    due = client.get("/api/telegram/due").json()
    assert due["url"] == due["product_url"] == "https://www.amazon.com.br/dp/B0ABCD1234"
    r = client.post(f"/api/telegram/items/{due['id']}/capture", json={
        "title": "Fone JBL Tune 520BT", "price": 249.0, "original_price": 399.0, "store": "Amazon",
        "page_url": "https://www.amazon.com.br/dp/B0ABCD1234?tag=outro-20", "affiliate_link": "https://amzn.to/3xyz"})
    assert r.status_code == 200 and r.json()["status"] == "queued", r.json()
    with Session() as db:
        product = db.get(Product, r.json()["product_id"])
        assert product.affiliate_url == "https://www.amazon.com.br/dp/B0ABCD1234?tag=base92-20" and product.marketplace == "Amazon"
        pub = db.query(Publication).one()
        assert "tag=base92-20" in pub.message and "outro-20" not in pub.message and "amzn.to" not in pub.message
        assert pub.outgoing_message.rstrip().endswith("(Brasília), sujeitos a alteração.")
