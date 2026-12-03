"""Shopee pela API oficial de afiliados (Open API, GraphQL): dados do produto e o SEU link curto de afiliado.

Credenciais no .env do servidor (SHOPEE_APP_ID e SHOPEE_APP_SECRET, do portal de afiliados da Shopee > Open API).
Nunca vão para a extensão nem saem na API do painel."""
import hashlib
import json
import os
import re
import time
from dataclasses import dataclass
from urllib.parse import parse_qs, unquote, urlsplit
import requests

ENDPOINT = "https://open-api.affiliate.shopee.com.br/graphql"
SUB_ID = "autopost"
_HOST = re.compile(r"(^|\.)shopee\.com\.br$", re.I)
_SHORT = re.compile(r"(^|\.)(s\.shopee\.com\.br|shope\.ee|shp\.ee)$", re.I)
# Nome-do-produto-i.<loja>.<item> | /product/<loja>/<item> | /<usuario>/<loja>/<item>
_IDS = [re.compile(r"-i\.(\d{3,})\.(\d{3,})", re.I), re.compile(r"/product/(\d{3,})/(\d{3,})", re.I),
        re.compile(r"^/[^/]+/(\d{3,})/(\d{3,})/?$")]


class ShopeeError(RuntimeError):
    pass


def _host(url: str) -> str:
    try:
        return (urlsplit(url or "").hostname or "").lower()
    except ValueError:
        return ""


def is_shopee(url: str) -> bool:
    host = _host(url)
    return bool(_HOST.search(host) or _SHORT.search(host))


def is_short(url: str) -> bool:
    return bool(_SHORT.search(_host(url)))


def ids_of(url: str, depth: int = 0) -> tuple[int, int] | None:
    """(loja, item) do link de produto da Shopee. Segue o endereço dentro de links universais (?redir=...)."""
    if not url or depth > 3 or not _HOST.search(_host(url)) or is_short(url):
        return None
    parts = urlsplit(url)
    path = unquote(parts.path)
    for pattern in _IDS:
        if m := pattern.search(path):
            return int(m.group(1)), int(m.group(2))
    query = parse_qs(parts.query)
    if query.get("shopid") and query.get("itemid"):
        try:
            return int(query["shopid"][0]), int(query["itemid"][0])
        except ValueError:
            return None
    for key in ("redir", "url", "deep_and_deferred", "deep_link"):
        for value in query.get(key, []):
            if found := ids_of(unquote(value), depth + 1):
                return found
    return None


def product_url(url: str) -> str | None:
    """Endereço limpo do produto (sem afiliado nem rastreio de ninguém) ou None se não é produto."""
    found = ids_of(url)
    return f"https://shopee.com.br/product/{found[0]}/{found[1]}" if found else None


def credentials() -> tuple[str, str]:
    return os.getenv("SHOPEE_APP_ID", "").strip(), os.getenv("SHOPEE_APP_SECRET", "").strip()


def configured() -> bool:
    return all(credentials())


def signature(app_id: str, secret: str, timestamp: int, payload: str) -> str:
    return hashlib.sha256(f"{app_id}{timestamp}{payload}{secret}".encode()).hexdigest()


def call(query: str, post=None) -> dict:
    """Uma chamada GraphQL assinada. Devolve "data" ou levanta ShopeeError com o motivo em português."""
    app_id, secret = credentials()
    if not app_id or not secret:
        raise ShopeeError("Faltam SHOPEE_APP_ID e SHOPEE_APP_SECRET no .env do servidor.")
    payload = json.dumps({"query": query}, separators=(",", ":"))
    ts = int(time.time())
    headers = {"Content-Type": "application/json",
               "Authorization": f"SHA256 Credential={app_id}, Timestamp={ts}, Signature={signature(app_id, secret, ts, payload)}"}
    try:
        r = (post or requests.post)(ENDPOINT, data=payload, headers=headers, timeout=15)
    except requests.RequestException as exc:
        raise ShopeeError(f"Sem conexão com a API da Shopee: {str(exc)[:200]}") from exc
    try:
        body = r.json()
    except ValueError as exc:
        raise ShopeeError(f"A API da Shopee respondeu {r.status_code} sem JSON.") from exc
    if body.get("errors"):
        first = body["errors"][0]
        code = (first.get("extensions") or {}).get("code", "")
        raise ShopeeError(f"API da Shopee: {first.get('message', 'erro')}{f' (código {code})' if code else ''}"[:500])
    if r.status_code != 200 or "data" not in body:
        raise ShopeeError(f"A API da Shopee respondeu {r.status_code}.")
    return body["data"] or {}


@dataclass
class Offer:
    title: str
    price: float | None
    original_price: float | None
    image_url: str
    store: str
    rating: float | None
    sales: int | None
    commission_rate: float | None
    available: bool = True


def _num(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def parse_offer(node: dict | None) -> Offer:
    """Nó de productOfferV2 → dados do produto. Sem nó: a Shopee não oferece mais o item (esgotado ou fora do programa)."""
    if not node:
        return Offer("", None, None, "", "", None, None, None, available=False)
    price = _num(node.get("price")) or _num(node.get("priceMin"))
    rate = _num(node.get("priceDiscountRate"))
    # "De" só quando a própria Shopee informa o desconto (nada inventado).
    original = round(price / (1 - rate / 100), 2) if price and rate and 5 <= rate < 95 else None
    sales = node.get("sales")
    return Offer(title=(node.get("productName") or "").strip(), price=price, original_price=original,
                 image_url=node.get("imageUrl") or "", store=(node.get("shopName") or "Shopee").strip(),
                 rating=_num(node.get("ratingStar")), sales=int(sales) if str(sales or "").isdigit() else None,
                 commission_rate=_num(node.get("commissionRate")))


def get_offer(shop_id: int, item_id: int, post=None) -> Offer:
    data = call(f"{{productOfferV2(shopId:{int(shop_id)},itemId:{int(item_id)},limit:1){{nodes{{itemId shopId productName "
                "price priceMin priceMax priceDiscountRate imageUrl shopName ratingStar sales commissionRate}}}}}}", post)
    nodes = ((data.get("productOfferV2") or {}).get("nodes")) or []
    node = next((n for n in nodes if str(n.get("itemId")) == str(item_id)), nodes[0] if nodes else None)
    return parse_offer(node)


def short_link(url: str, sub_id: str = SUB_ID, post=None) -> str:
    """O SEU link curto de afiliado (s.shopee.com.br/...) para o produto."""
    sub = re.sub(r"[^A-Za-z0-9]", "", sub_id)[:50] or SUB_ID
    data = call(f'mutation{{generateShortLink(input:{{originUrl:{json.dumps(url)},subIds:[{json.dumps(sub)}]}}){{shortLink}}}}', post)
    link = ((data.get("generateShortLink") or {}).get("shortLink") or "").strip()
    if not link.startswith("https://"):
        raise ShopeeError("A API da Shopee não devolveu o link de afiliado.")
    return link


def is_affiliate_link(url: str) -> bool:
    return is_short(url or "")
