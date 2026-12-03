"""Amazon sem a API de produtos: link de Associados com a SUA tag (montado pelo servidor) e preço lido pela
extensão no seu Chrome. Quando a PA-API for liberada, só a leitura muda (servidor em vez do Chrome).

Tag no .env do servidor: AMAZON_TAG (ex.: seunome-20). Não é segredo, mas fica num lugar só."""
import os
import re
from datetime import datetime
from urllib.parse import parse_qs, unquote, urlsplit
from zoneinfo import ZoneInfo

_HOST = re.compile(r"(^|\.)amazon\.com\.br$", re.I)
_SHORT = re.compile(r"(^|\.)(amzn\.to|a\.co)$", re.I)
_ASIN = re.compile(r"/(?:dp|gp/product|gp/aw/d|exec/obidos/asin|o/asin)/([A-Z0-9]{10})(?:[/?]|$)", re.I)
_TAG = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{1,60}-2\d$")
TZ = ZoneInfo("America/Sao_Paulo")


def _host(url: str) -> str:
    try:
        return (urlsplit(url or "").hostname or "").lower()
    except ValueError:
        return ""


def is_amazon(url: str) -> bool:
    host = _host(url)
    return bool(_HOST.search(host) or _SHORT.search(host))


def asin_of(url: str, depth: int = 0) -> str | None:
    if not url or depth > 3 or not _HOST.search(_host(url)):
        return None
    parts = urlsplit(url)
    if m := _ASIN.search(unquote(parts.path) + "/"):
        return m.group(1).upper()
    query = parse_qs(parts.query)
    for value in query.get("asin", []) + query.get("ASIN", []):
        if re.fullmatch(r"[A-Z0-9]{10}", value.upper()):
            return value.upper()
    for value in query.get("url", []) + query.get("redirectUrl", []):
        if found := asin_of(unquote(value), depth + 1):
            return found
    return None


def product_url(url: str) -> str | None:
    """Endereço limpo do produto (sem a tag nem o rastreio de quem postou) ou None se não é produto."""
    asin = asin_of(url)
    return f"https://www.amazon.com.br/dp/{asin}" if asin else None


def tag() -> str:
    value = os.getenv("AMAZON_TAG", "").strip()
    return value if _TAG.match(value) else ""


def configured() -> bool:
    return bool(tag())


def affiliate_link(url: str) -> str:
    """Link de Associados no formato oficial: o endereço do produto com ?tag=<sua tag>."""
    clean, own = product_url(url), tag()
    if not clean or not own:
        return ""
    return f"{clean}?tag={own}"


def is_affiliate_link(url: str) -> bool:
    own = tag()
    return bool(own and product_url(url) and f"tag={own}" in (url or ""))


def price_stamp(captured_at: datetime | None) -> str:
    """Aviso que a Amazon pede ao mostrar preço fora da API: quando foi visto e que pode mudar."""
    if captured_at is None:
        return ""
    local = captured_at.astimezone(TZ)
    return f"Preço e disponibilidade de {local:%d/%m} às {local:%H:%M} (Brasília), sujeitos a alteração."
