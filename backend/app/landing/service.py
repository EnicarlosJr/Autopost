"""Páginas de grupo: arquivos do .zip, Pixel da Meta e o rastreio do clique em "Entrar no grupo". Puro: sem banco e sem rede."""
import html
import io
import json
import re
import secrets
import time
import unicodedata
import zipfile
from dataclasses import dataclass
from urllib.parse import unquote_plus, urlsplit

MAX_ZIP_BYTES = 40 * 1024 * 1024     # o .zip enviado
MAX_TOTAL_BYTES = 60 * 1024 * 1024   # tudo descompactado
MAX_FILES = 80
TYPES = {
    "html": "text/html; charset=utf-8", "htm": "text/html; charset=utf-8", "css": "text/css; charset=utf-8",
    "js": "text/javascript; charset=utf-8", "json": "application/json", "txt": "text/plain; charset=utf-8",
    "png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "webp": "image/webp", "gif": "image/gif",
    "svg": "image/svg+xml", "ico": "image/x-icon", "avif": "image/avif",
    "mp4": "video/mp4", "webm": "video/webm", "mp3": "audio/mpeg",
    "woff": "font/woff", "woff2": "font/woff2", "ttf": "font/ttf", "otf": "font/otf",
}
INVITE = re.compile(r"https://chat\.whatsapp\.com/[A-Za-z0-9]{10,40}")
_SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{1,58}[a-z0-9]$")
_PIXEL = re.compile(r"^\d{8,20}$")
EVENTS = ("Lead", "Contact", "CompleteRegistration", "Subscribe", "SubmitApplication")


class PageError(ValueError):
    pass


@dataclass
class PageFile:
    path: str
    content_type: str
    data: bytes


def slugify(text: str) -> str:
    plain = unicodedata.normalize("NFD", (text or "").lower())
    plain = "".join(c for c in plain if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z0-9]+", "-", plain).strip("-")[:60]


def valid_slug(slug: str) -> bool:
    return bool(_SLUG.match(slug or ""))


def valid_pixel(pixel_id: str) -> bool:
    return not pixel_id or bool(_PIXEL.match(pixel_id))


def valid_invite(url: str) -> bool:
    """Convite do grupo (chat.whatsapp.com) ou conversa (wa.me). Nunca outro site: o clique vai direto para ele."""
    try:
        parts = urlsplit(url or "")
    except ValueError:
        return False
    return parts.scheme == "https" and (parts.hostname or "").lower() in ("chat.whatsapp.com", "wa.me", "api.whatsapp.com")


def read_zip(data: bytes) -> list[PageFile]:
    """Arquivos do site. Aceita a pasta inteira compactada (com ou sem uma pasta por fora); precisa de um index.html."""
    if len(data) > MAX_ZIP_BYTES:
        raise PageError(f"O .zip passa de {MAX_ZIP_BYTES // 1024 // 1024} MB.")
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise PageError("Arquivo inválido: envie a pasta do site compactada em .zip.") from exc
    entries = [i for i in archive.infolist() if not i.is_dir() and not _hidden(i.filename)]
    if not entries:
        raise PageError("O .zip está vazio.")
    if len(entries) > MAX_FILES:
        raise PageError(f"O .zip tem mais de {MAX_FILES} arquivos.")
    if sum(i.file_size for i in entries) > MAX_TOTAL_BYTES:
        raise PageError(f"Os arquivos passam de {MAX_TOTAL_BYTES // 1024 // 1024} MB descompactados.")
    names = [i.filename.replace("\\", "/") for i in entries]
    prefix = _common_folder(names)
    files: list[PageFile] = []
    for info, name in zip(entries, names):
        path = name[len(prefix):]
        if not path or path.startswith("/") or any(part in ("", ".", "..") for part in path.split("/")) or len(path) > 200:
            raise PageError(f"Caminho inválido no .zip: {name[:80]}")
        ext = path.rsplit(".", 1)[-1].lower() if "." in path else ""
        if ext not in TYPES:
            raise PageError(f'Tipo de arquivo não aceito: "{path}". Aceitos: {", ".join(sorted(TYPES))}.')
        files.append(PageFile(path, TYPES[ext], archive.read(info)))
    if not any(f.path == "index.html" for f in files):
        raise PageError("O .zip precisa ter um index.html (a página).")
    return files


def _hidden(name: str) -> bool:
    return any(part.startswith(".") or part == "__MACOSX" for part in name.replace("\\", "/").split("/"))


def _common_folder(names: list[str]) -> str:
    """"site/index.html", "site/logo.png" → "site/" (pasta por fora no .zip)."""
    if any("/" not in n for n in names):
        return ""
    first = names[0].split("/", 1)[0] + "/"
    return first if all(n.startswith(first) for n in names) else ""


def invite_in(page_html: str) -> str:
    match = INVITE.search(page_html or "")
    return match.group(0) if match else ""


def title_in(page_html: str) -> str:
    match = re.search(r"<title[^>]*>(.*?)</title>", page_html or "", re.I | re.S)
    return html.unescape(match.group(1)).strip()[:160] if match else ""


def new_event_id(kind: str) -> str:
    return f"{kind[0]}{int(time.time() * 1000):x}{secrets.token_hex(6)}"


_EVENT_ID = re.compile(r"^[A-Za-z0-9_-]{6,64}$")


def clean_utm(value: str | None, limit: int = 160) -> str:
    """UTM legível: desfaz a codificação (dupla, às vezes: "%5BB92%5D+LEAD" → "[B92] LEAD") e descarta
    macro da Meta que não foi preenchida ("{{campaign.name}}", quando alguém abre o link do anúncio fora dele)."""
    text = (value or "").strip()
    for _ in range(2):
        if "%" not in text and "+" not in text:
            break
        text = unquote_plus(text).strip()
    if "{{" in text or "}}" in text:
        return ""
    return text[:limit]


def clean_event_id(value: str | None, kind: str) -> str:
    return value if value and _EVENT_ID.match(value) else new_event_id(kind)


def fbc_from(fbclid: str, cookie: str = "") -> str:
    """Identificador do clique no anúncio, no formato da Meta (fb.1.<ms>.<fbclid>)."""
    if cookie and cookie.startswith("fb.") and len(cookie) < 500:
        return cookie
    if fbclid and len(fbclid) < 400:
        return f"fb.1.{int(time.time() * 1000)}.{fbclid}"
    return ""


def meta_event(name: str, event_id: str, url: str, ip: str, user_agent: str, fbp: str = "", fbc: str = "",
               content_name: str = "", at: int | None = None) -> dict:
    """Um evento da API de Conversões. Só dados técnicos do navegador (IP, navegador, cookies da Meta):
    nada de telefone, e-mail ou nome."""
    user = {k: v for k, v in (("client_ip_address", ip), ("client_user_agent", user_agent[:500]),
                              ("fbp", fbp[:500]), ("fbc", fbc[:500])) if v}
    event = {"event_name": name, "event_time": at or int(time.time()), "event_id": event_id, "action_source": "website",
             "event_source_url": url[:1000], "user_data": user}
    if content_name:
        event["custom_data"] = {"content_name": content_name[:160]}
    return event


def pixel_head(pixel_id: str, view_id: str) -> str:
    """Código base do Pixel da Meta com o PageView (mesmo event_id da API de Conversões: a Meta conta uma vez só)."""
    if not pixel_id:
        return ""
    return ("<script>!function(f,b,e,v,n,t,s){if(f.fbq)return;n=f.fbq=function(){n.callMethod?n.callMethod.apply(n,arguments)"
            ":n.queue.push(arguments)};if(!f._fbq)f._fbq=n;n.push=n;n.loaded=!0;n.version='2.0';n.queue=[];t=b.createElement(e);"
            "t.async=!0;t.src=v;s=b.getElementsByTagName(e)[0];s.parentNode.insertBefore(t,s)}(window,document,'script',"
            "'https://connect.facebook.net/en_US/fbevents.js');"
            f"fbq('init',{json.dumps(pixel_id)});fbq('track','PageView',{{}},{{eventID:{json.dumps(view_id)}}});</script>"
            f'<noscript><img height="1" width="1" style="display:none" alt="" '
            f'src="https://www.facebook.com/tr?id={html.escape(pixel_id)}&amp;ev=PageView&amp;noscript=1"></noscript>')


def tracker(slug: str, lead_event: str, group: str) -> str:
    """Todo link de entrar no grupo (chat.whatsapp.com, wa.me ou .js-link) passa por /grupo/<slug>/entrar:
    o Pixel dispara o evento no navegador e o servidor manda o mesmo evento pela API de Conversões antes de abrir o convite."""
    enter = f"/grupo/{slug}/entrar"
    return ("<script>(()=>{"
            f"const ENTER={json.dumps(enter)},EV={json.dumps(lead_event)},GROUP={json.dumps(group)};"
            r"const join=a=>a&&a.href&&(/chat\.whatsapp\.com|wa\.me\/|api\.whatsapp\.com/i.test(a.href)||a.classList.contains('js-link')||a.pathname===ENTER);"
            "const id=()=>'c'+Date.now().toString(16)+Math.random().toString(16).slice(2,14);"
            "const url=e=>{const q=new URLSearchParams(location.search);if(e)q.set('eid',e);const s=q.toString();return ENTER+(s?'?'+s:'')};"
            "for(const a of document.querySelectorAll('a'))if(join(a)){a.href=url('');a.removeAttribute('target')}"
            "document.addEventListener('click',ev=>{const a=ev.target.closest&&ev.target.closest('a');if(!join(a))return;"
            "ev.preventDefault();const e=id();try{window.fbq&&fbq('track',EV,{content_name:GROUP},{eventID:e})}catch(_){}"
            "setTimeout(()=>{location.href=url(e)},250)},true);"
            "})()</script>")


def render(page_html: str, *, slug: str, pixel_id: str, view_id: str, lead_event: str, group: str) -> str:
    """index.html com o Pixel no <head> e o rastreio do clique no fim do <body> (depois dos scripts da página)."""
    head = pixel_head(pixel_id, view_id)
    if head:
        match = re.search(r"</head\s*>", page_html, re.I)
        page_html = page_html[:match.start()] + head + page_html[match.start():] if match else head + page_html
    script = tracker(slug, lead_event, group)
    matches = list(re.finditer(r"</body\s*>", page_html, re.I))
    return page_html[:matches[-1].start()] + script + page_html[matches[-1].start():] if matches else page_html + script


def byte_range(header: str | None, size: int) -> tuple[int, int] | None:
    """"bytes=100-" → (100, size-1). Vídeo no iPhone só toca com Range. None = arquivo inteiro; ValueError = 416."""
    if not header or not header.startswith("bytes=") or "," in header:
        return None
    start_text, _, end_text = header[6:].strip().partition("-")
    try:
        if start_text:
            start = int(start_text)
            end = int(end_text) if end_text else size - 1
        else:
            length = int(end_text)
            start, end = max(0, size - length), size - 1
    except ValueError:
        return None
    end = min(end, size - 1)
    if start > end or start >= size:
        raise ValueError("faixa fora do arquivo")
    return start, end
