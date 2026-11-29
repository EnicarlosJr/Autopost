from app.publications.messages import (
    clean_coupon,
    render_template,
    discount_percent,
    is_legacy_offer_text,
    normalize_offer_text,
    standard_offer_text,
)
from app.models.product import Product

FOOTER = "\n\n_Preço e estoque podem mudar a qualquer momento._"

def test_offer_with_previous_price_shows_discount():
    product = Product(title="Tênis Puma 180", price=193.90, original_price=599.90, affiliate_url="https://meli.la/2T8VGbS")
    assert standard_offer_text(product) == (
        "🔥 *Tênis Puma 180*\n\n"
        "❌ De ~R$ 599,90~\n"
        "💸 Por *R$ 193,90* (67% OFF)\n\n"
        "🛒 Compre aqui: https://meli.la/2T8VGbS"
    ) + FOOTER

def test_offer_without_previous_price_has_no_discount_line():
    product = Product(title="Cafeteira", price=80, affiliate_url="https://example.com/a")
    assert standard_offer_text(product) == "🔥 *Cafeteira*\n\n💸 Por *R$ 80,00*\n\n🛒 Compre aqui: https://example.com/a" + FOOTER

def test_offer_does_not_invent_missing_prices():
    product = Product(title="Fone", affiliate_url="https://example.com/afiliado")
    text = standard_offer_text(product)
    assert "R$" not in text and "OFF" not in text
    assert text == "🔥 *Fone*\n\n🛒 Compre aqui: https://example.com/afiliado" + FOOTER

def test_thousands_are_formatted_in_brazilian_style():
    product = Product(price=1299.9, original_price=1999, affiliate_url="https://x.example")
    text = standard_offer_text(product)
    assert text.startswith("❌ De ~R$ 1.999,00~") and "💸 Por *R$ 1.299,90* (34% OFF)" in text

def test_discount_ignores_equal_or_lower_previous_price():
    assert discount_percent(100, 100) is None
    assert discount_percent(100, 90) is None
    assert discount_percent(None, 90) is None

def test_normalize_removes_legacy_prefix_and_affiliate_footer():
    message = (
        "#publi\n\nOferta antiga\n\n"
        "Link de afiliado: posso receber comissão pela compra, sem custo adicional para você."
    )
    assert normalize_offer_text(message) == "Oferta antiga"

def test_normalize_preserves_publi_text_after_the_first_line():
    assert normalize_offer_text("#publi\n\nOferta\n\n#publi") == "Oferta\n\n#publi"

def test_legacy_offer_detection_only_matches_a_leading_label():
    assert is_legacy_offer_text("#publi\n\nOferta antiga")
    assert not is_legacy_offer_text("Oferta\n\n#publi")

def test_price_condition_is_shown_next_to_the_price():
    product = Product(price=4435, original_price=7999.9, price_note="no Pix", affiliate_url="https://meli.la/23TfLf1")
    text = standard_offer_text(product)
    assert "❌ De ~R$ 7.999,90~\n💸 Por *R$ 4.435,00* no Pix (44% OFF)" in text

def test_coupon_line_appears_only_when_the_listing_has_a_coupon():
    product = Product(title="Notebook", price=3399, original_price=5855, affiliate_url="https://meli.la/abc",
                      coupon="R$3.199 com Cupom")
    text = standard_offer_text(product)
    assert "💸 Por *R$ 3.399,00* (41% OFF)\n🎟️ R$3.199 com cupom (ative no anúncio)\n\n🛒" in text
    product.coupon = ""
    assert "🎟️" not in standard_offer_text(product)

def test_coupon_text_is_cleaned():
    assert clean_coupon("  10% OFF   com Cupom ") == "10% OFF com cupom"
    assert clean_coupon("Compre R$150 e ganhe R$10 OFF") == "Cupom: Compre R$150 e ganhe R$10 OFF"
    assert clean_coupon("") == ""

DYNAMIC = "{chamada}\n\n*{titulo}*\n\n❌ De ~R$ {preco_de}~\n💸 Por R$ {preco_por}{desconto}\n{condicoes}\n\n🛒 {link}"

def test_dynamic_template_follows_each_product():
    pix = Product(title="Notebook", price=3399, original_price=5855, price_note="no Pix", regular_price=3899,
                  coupon="R$3.199 com Cupom", affiliate_url="https://meli.la/a")
    assert render_template(DYNAMIC, pix) == (
        "🔥 OFERTA IMPERDÍVEL! 🔥\n\n*Notebook*\n\n❌ De ~R$ 5.855,00~\n💸 Por R$ 3.399,00 (41% OFF)\n"
        "💠 Preço no Pix · No cartão: R$ 3.899,00\n🎟️ R$3.199 com cupom (ative no anúncio)\n\n🛒 https://meli.la/a")
    plain = Product(title="Cafeteira", price=80, affiliate_url="https://meli.la/b")
    assert render_template(DYNAMIC, plain) == "🛍️ OFERTA\n\n*Cafeteira*\n\n💸 Por R$ 80,00\n\n🛒 https://meli.la/b"
    mp = Product(title="Fone", price=21.99, original_price=25.99, price_note="com saldo no Mercado Pago",
                 regular_price=24.5, affiliate_url="https://meli.la/c")
    text = render_template(DYNAMIC, mp)
    assert text.startswith("🔥 SUPER OFERTA! 🔥")
    assert "💳 Preço com conta no Mercado Pago · Pix ou cartão: R$ 24,50" in text
