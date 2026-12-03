"""Produtos de lojas com API oficial (por enquanto a Shopee): cadastro, preço e link de afiliado pelo servidor."""
import logging
from datetime import timedelta
from types import SimpleNamespace
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from app.models.product import Product
from app.models.publication import Publication
from app.products.urls import normalize_product_url
from app.stores import shopee

log = logging.getLogger(__name__)
SHOPEE_PREFIX = "https://shopee.com.br/product/"
SOURCE = "shopee_api"           # products.data_source dos produtos lidos pela API da Shopee
PRICE_AHEAD_MINUTES = 20        # confere o preço das que saem nos próximos 20 min


def is_api_product(product: Product) -> bool:
    return (product.original_url or "").startswith(SHOPEE_PREFIX)


def refresh(db: Session, product: Product, post=None) -> Product:
    """Relê o produto da Shopee pela API e garante o SEU link curto de afiliado. ShopeeError se a API falhar."""
    from app.products.service import apply_capture
    kw = {"post": post} if post else {}
    ids = shopee.ids_of(product.original_url)
    if ids is None:
        raise shopee.ShopeeError("Link da Shopee sem o código do produto.")
    offer = shopee.get_offer(*ids, **kw)
    link = ""
    if offer.available and not shopee.is_affiliate_link(product.affiliate_url):
        link = shopee.short_link(product.original_url, **kw)
    data = SimpleNamespace(title=offer.title, description="", store=offer.store, affiliate_link=link,
                           available=offer.available, price=offer.price, original_price=offer.original_price,
                           price_note="", regular_price=None, price_conditions="", coupon="", image_url=offer.image_url)
    apply_capture(db, product, data)
    product.marketplace = "Shopee"
    if offer.available:
        product.data_source = SOURCE
    return product


def shopee_product(db: Session, url: str, post=None) -> Product:
    """Produto da Shopee pelo endereço limpo: cadastra se for novo e lê pela API."""
    original = normalize_product_url(url)
    product = db.scalar(select(Product).where(Product.original_url == original))
    if product is None:
        product = Product(original_url=original, affiliate_url=original, marketplace="Shopee", category="",
                          notes="Veio das ofertas copiadas", status="processing")
        db.add(product)
        db.flush()
    return refresh(db, product, post)


def refresh_upcoming(db: Session, post=None, limit: int = 5) -> int:
    """Confere pela API o preço dos produtos da Shopee das publicações que saem logo (regra 4).
    Esgotado vai para Falhas antes do horário."""
    from app.publications.groups import MOVABLE, fail_unavailable
    from app.publications.service import now, price_check_minutes
    if not shopee.configured():
        return 0
    at = now()
    rows = db.scalars(select(Product).join(Publication, Publication.product_id == Product.id)
                      .where(Publication.status.in_(MOVABLE), Product.original_url.startswith(SHOPEE_PREFIX),
                             (Publication.scheduled_at.is_(None)) | (Publication.scheduled_at <= at + timedelta(minutes=PRICE_AHEAD_MINUTES)),
                             (Product.captured_at.is_(None)) | (Product.captured_at < at - timedelta(minutes=price_check_minutes())))
                      .group_by(Product.id).order_by(func.min(Publication.scheduled_at)).limit(limit))
    done = 0
    for product in list(rows):
        try:
            refresh(db, product, post)
        except shopee.ShopeeError as exc:
            log.warning("Shopee: preço não conferido (produto %s): %s", product.id, exc)
            continue
        if product.availability == "indisponível":
            fail_unavailable(db, product)
        done += 1
    db.flush()
    return done
