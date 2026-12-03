"""Leitura das mensagens do Telegram e dos links de produto. Puro: sem banco e sem rede."""
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from urllib.parse import parse_qs, urlsplit
from bs4 import BeautifulSoup

MAX_LINKS_PER_MESSAGE = 3


@dataclass
class Message:
    id: int
    text: str
    links: list[str] = field(default_factory=list)
    posted_at: datetime | None = None


_USERNAME = re.compile(r"^[A-Za-z][A-Za-z0-9_]{3,63}$")


def channel_username(value: str) -> str | None:
    """"@canal", "t.me/canal", "https://t.me/s/canal" ou "canal" viram "canal". Convite (+abc) não é público."""
    value = (value or "").strip()
    value = re.sub(r"^(https?://)?(www\.)?(t|telegram)\.me/", "", value, flags=re.I)
    value = value.removeprefix("s/").removeprefix("@").split("?")[0].split("/")[0]
    return value if _USERNAME.match(value) else None


_URL = re.compile(r"https?://[^\s<>\"'()\[\]{}]+", re.I)
# Link do Mercado Livre escrito sem "https://" (ex.: "meli.la/2AbC" ou "mercadolivre.com/sec/1xY").
_BARE_ML = re.compile(r"(?<![\w./@-])((?:www\.|[a-z0-9-]+\.)?(?:meli\.la|mercadolivre\.com(?:\.br)?|mercadolibre\.com)/[^\s<>\"'()\[\]{}]+)", re.I)


def links_in(text: str, hrefs: list[str] | None = None) -> list[str]:
    """Links da mensagem, na ordem, sem repetir. Os do texto (com ou sem "https://", no caso do Mercado Livre)
    e os dos botões/hiperlinks."""
    found: list[str] = []
    bare = ["https://" + m for m in _BARE_ML.findall(_URL.sub(" ", text or ""))]
    for raw in [*_URL.findall(text or ""), *bare, *(hrefs or [])]:
        url = raw.rstrip(".,;:!?…*_~")
        if url.lower().startswith(("http://", "https://")) and url not in found:
            found.append(url)
    return found


def parse_public_page(html: str) -> list[Message]:
    """Mensagens da página pública do canal (https://t.me/s/<canal>), da mais antiga para a mais nova."""
    soup = BeautifulSoup(html or "", "html.parser")
    messages: dict[int, Message] = {}
    for node in soup.select("div.tgme_widget_message[data-post]"):
        try:
            message_id = int(node["data-post"].rsplit("/", 1)[1])
        except (ValueError, IndexError):
            continue
        body = node.select_one(".tgme_widget_message_text")
        hrefs: list[str] = []
        text = ""
        if body is not None:
            for br in body.find_all("br"):
                br.replace_with("\n")
            text = body.get_text().strip()
            hrefs = [a.get("href", "") for a in body.find_all("a")]
        # Botões abaixo da mensagem ("Comprar", "Ver oferta").
        hrefs += [a.get("href", "") for a in node.select(".tgme_widget_message_inline_button, a.tgme_widget_message_inline_button")]
        posted = None
        stamp = node.select_one("time[datetime]")
        if stamp is not None:
            try:
                posted = datetime.fromisoformat(stamp["datetime"])
            except ValueError:
                posted = None
        messages[message_id] = Message(message_id, text, links_in(text, [h for h in hrefs if h]), posted)
    return [messages[k] for k in sorted(messages)]


# --- Links do Mercado Livre -------------------------------------------------------------------

_ML_HOST = re.compile(r"(^|\.)(mercadolivre\.com\.br|mercadolivre\.com|mercadolibre\.com)$", re.I)
_SHORT_HOST = re.compile(r"(^|\.)meli\.la$", re.I)
# Lojas e sites que nunca levam a um produto do Mercado Livre: nem vale seguir o link.
_OTHER_HOSTS = re.compile(r"(^|\.)(amazon\.com(\.br)?|amzn\.to|shopee\.com\.br|shope\.ee|magazineluiza\.com\.br|magalu\.com|"
                          r"aliexpress\.com|s\.click\.aliexpress\.com|kabum\.com\.br|t\.me|telegram\.me|instagram\.com|"
                          r"whatsapp\.com|wa\.me|chat\.whatsapp\.com|youtube\.com|youtu\.be|tiktok\.com|facebook\.com)$", re.I)


def _host(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""


def is_ml(url: str) -> bool:
    host = _host(url)
    return bool(_ML_HOST.search(host) or _SHORT_HOST.search(host))


def is_other_store(url: str) -> bool:
    return bool(_OTHER_HOSTS.search(_host(url)))


def is_short_ml(url: str) -> bool:
    """Link que só redireciona (meli.la, mercadolivre.com/sec/...): não diz qual é o produto."""
    host, path = _host(url), urlsplit(url).path if url else ""
    return bool(_SHORT_HOST.search(host)) or (bool(_ML_HOST.search(host)) and path.lower().startswith("/sec/"))


_CATALOG = re.compile(r"/p/(MLB\d{5,})", re.I)
_USER_PRODUCT = re.compile(r"/up/(MLBU\d{5,})", re.I)
_ITEM = re.compile(r"\bMLB-?(\d{6,})", re.I)


def ml_product_url(url: str) -> str | None:
    """Endereço limpo do produto (sem parâmetros de afiliado de ninguém) ou None se o link não é de produto."""
    if not url or not _ML_HOST.search(_host(url)):
        return None
    parts = urlsplit(url)
    if parts.path.lower().startswith("/sec/"):
        return None
    if m := _CATALOG.search(parts.path):
        return f"https://www.mercadolivre.com.br/p/{m.group(1).upper()}"
    if m := _USER_PRODUCT.search(parts.path):
        return f"https://www.mercadolivre.com.br/up/{m.group(1).upper()}"
    if m := _ITEM.search(parts.path):
        return f"https://produto.mercadolivre.com.br/MLB-{m.group(1)}"
    # Alguns links trazem o anúncio só na consulta (?item_id=MLB123 ou ?wid=MLB123).
    query = parse_qs(parts.query)
    for name in ("item_id", "wid", "id"):
        for value in query.get(name, []):
            if m := _ITEM.search(value):
                return f"https://produto.mercadolivre.com.br/MLB-{m.group(1)}"
    return None


_META_REFRESH = re.compile(r"""<meta[^>]+http-equiv=["']?refresh["']?[^>]*content=["'][^"']*?url=['"]?([^"'>\s]+)""", re.I)
_JS_LOCATION = re.compile(r"""(?:window\.|document\.|top\.)?location(?:\.href)?\s*(?:=|\.replace\(|\.assign\()\s*["']([^"']+)["']""", re.I)
_ML_IN_PAGE = re.compile(r"""https?:(?://|\\/\\/)(?:[a-z0-9-]+\.)*(?:meli\.la|mercadolivre\.com(?:\.br)?|mercadolibre\.com)[^"'<>\s]*""", re.I)


def page_redirect(html: str) -> str | None:
    """Destino de uma página de redirecionamento (encurtadores que não usam 301/302): meta refresh,
    location em JavaScript ou, por último, o primeiro link do Mercado Livre da página."""
    html = (html or "")[:300_000]
    for pattern in (_META_REFRESH, _JS_LOCATION):
        if m := pattern.search(html):
            target = m.group(1).replace("\\/", "/").replace("&amp;", "&")
            if target.lower().startswith(("http://", "https://")):
                return target
    if m := _ML_IN_PAGE.search(html):
        return m.group(0).replace("\\/", "/").replace("&amp;", "&")
    return None


def is_social(url: str) -> bool:
    """Página do afiliado no Mercado Livre (/social/<nome>), para onde o meli.la leva."""
    return bool(_ML_HOST.search(_host(url))) and urlsplit(url).path.lower().startswith("/social/")


_CARD = re.compile(r'"metadata":\{"id":"(MLB\d+)"(?:(?!"metadata":\{).)*?"url":"([^"]+)"', re.S)


def featured_product(page: str) -> str | None:
    """Produto compartilhado na página /social/ do afiliado: o primeiro card depois do marcador "card-featured".

    Sem o marcador (a vitrine inteira do afiliado, /lists) não há produto: devolve None em vez de adivinhar."""
    start = (page or "").find("card-featured")
    if start < 0:
        return None
    m = _CARD.search(page, start)
    if not m:
        return None
    url = m.group(2).replace("\\u002F", "/").replace("\\/", "/")
    found = ml_product_url(url if url.startswith("http") else "https://" + url)
    return found or f"https://produto.mercadolivre.com.br/MLB-{m.group(1)[3:]}"


# --- Filtros -----------------------------------------------------------------------------------

def _plain(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", (text or "").lower()) if unicodedata.category(c) != "Mn")


def blocked_word(text: str, words: str) -> str | None:
    """Primeira palavra proibida que aparece no texto (sem diferenciar acento e maiúscula)."""
    plain = _plain(text)
    for word in (w.strip() for w in (words or "").splitlines()):
        if word and re.search(rf"(?<!\w){re.escape(_plain(word))}(?!\w)", plain):
            return word
    return None
