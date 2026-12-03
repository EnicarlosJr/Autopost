"""Telegram como fonte: lê os canais, acha o produto de cada link e agenda no WhatsApp com o SEU link e o SEU modelo.

O texto do canal nunca é copiado: ele só serve para achar o produto (regra 1, nada é inventado). A mensagem
enviada sai do modelo do perfil, com o #publi e o link de afiliado gerado no seu Chrome."""
import json
import logging
import random
import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import requests
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from app.models.product import Product
from app.models.publication import Publication
from app.models.telegram import TelegramAccount, TelegramItem, TelegramSource
from app.products.urls import normalize_product_url
from app.publications.service import approval_required, as_utc, conflict_reason, initial_status, offer_text, price_check_minutes
from app.stores import amazon, shopee
from app.telegram import client as tg
from app.telegram.parsing import (MAX_LINKS_PER_MESSAGE, Message, blocked_word, channel_username, featured_product, is_ml,
                                  is_other_store, is_short_ml, is_social, links_in, ml_product_url, parse_public_page)

log = logging.getLogger(__name__)
TZ = ZoneInfo("America/Sao_Paulo")
POLL_MINUTES = 2              # cada canal é lido no máximo a cada 2 min
LEASE_MINUTES = 10            # leitura na extensão sem resposta volta para a fila
MAX_ATTEMPTS = 3
STALE_HOURS = 3               # oferta de Telegram mais velha que isso não é copiada
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"


def now() -> datetime:
    return datetime.now(timezone.utc)


def groups_of(source: TelegramSource) -> list[str]:
    try:
        return [g for g in json.loads(source.groups or "[]") if isinstance(g, str) and g.strip()]
    except ValueError:
        return []


# --- Leitura dos canais ---------------------------------------------------------------------------

def fetch_public(username: str) -> tuple[list[Message], str]:
    """Página pública do canal (t.me/s/<canal>): funciona sem login para canais públicos com prévia ligada."""
    try:
        r = requests.get(f"https://t.me/s/{username}", headers={"User-Agent": UA, "Accept-Language": "pt-BR"}, timeout=20)
    except requests.RequestException as exc:
        raise tg.TelegramError(f"Não consegui abrir t.me/s/{username}: {str(exc)[:150]}") from exc
    if r.status_code != 200 or "/s/" not in r.url:
        raise tg.TelegramError(f"O canal @{username} não tem página pública. Se ele for privado, adicione pela sua conta do Telegram.")
    messages = parse_public_page(r.text)
    title = ""
    try:
        from bs4 import BeautifulSoup
        node = BeautifulSoup(r.text, "html.parser").select_one(".tgme_channel_info_header_title")
        title = node.get_text(strip=True) if node else ""
    except Exception:
        pass
    if not messages and "tgme_channel_info" not in r.text:
        raise tg.TelegramError(f"O canal @{username} não foi encontrado.")
    return messages, title


def read_source(db: Session, source: TelegramSource, min_id: int) -> tuple[list[Message], str]:
    if source.kind == "private":
        account = db.scalar(select(TelegramAccount).where(TelegramAccount.owner_id == source.owner_id))
        if account is None or account.status != "connected" or not account.session:
            raise tg.TelegramError("Conecte sua conta do Telegram para ler este canal privado.")
        return tg.fetch_private(account.session, source.channel, min_id, limit=1 if not min_id else 30)
    username = channel_username(source.channel)
    if not username:
        raise tg.TelegramError("Nome de canal inválido.")
    return fetch_public(username)


# --- Do link da mensagem ao produto ---------------------------------------------------------------

def follow_redirects(url: str, hops: int = 6) -> list[str]:
    """Endereços por onde o link passa, sem abrir a página final (o Mercado Livre bloqueia o servidor)."""
    seen = []
    current = url
    for _ in range(hops):
        if ml_product_url(current) or is_other_store(current):
            break
        try:
            r = requests.get(current, headers={"User-Agent": UA}, timeout=8, allow_redirects=False, stream=True)
            r.close()
        except requests.RequestException:
            break
        location = r.headers.get("location", "")
        if r.status_code not in (301, 302, 303, 307, 308) or not location:
            break
        current = requests.compat.urljoin(current, location)
        seen.append(current)
    return seen


def follow_store(url: str, finder, hops: int = 6) -> str | None:
    """Link curto de loja (s.shopee.com.br, shope.ee, amzn.to) → endereço limpo do produto, seguindo os redirecionamentos
    sem abrir a página final."""
    current = url
    for _ in range(hops):
        if found := finder(current):
            return found
        try:
            r = requests.get(current, headers={"User-Agent": UA}, timeout=8, allow_redirects=False, stream=True)
            r.close()
        except requests.RequestException:
            return None
        location = r.headers.get("location", "")
        if r.status_code not in (301, 302, 303, 307, 308) or not location:
            return None
        current = requests.compat.urljoin(current, location)
    return finder(current)


def follow_shopee(url: str) -> str | None:
    return follow_store(url, shopee.product_url)


def follow_amazon(url: str) -> str | None:
    return follow_store(url, amazon.product_url)


def resolve_amazon(url: str, follow=None) -> str | None:
    return amazon.product_url(url) or (follow or follow_amazon)(url)


def resolve_shopee(url: str, follow=None) -> str | None:
    return shopee.product_url(url) or (follow or follow_shopee)(url)


def fetch_social(url: str) -> str | None:
    """Produto em destaque na página /social/ do afiliado (o Mercado Livre entrega esta página ao servidor)."""
    try:
        r = requests.get(url, headers={"User-Agent": UA, "Accept-Language": "pt-BR"}, timeout=15)
    except requests.RequestException:
        return None
    if r.status_code != 200 or not is_social(r.url):
        return None
    return featured_product(r.text)


def resolve_link(url: str, follow=follow_redirects, social=fetch_social) -> tuple[str, str] | None:
    """(endereço do produto, link para a extensão abrir). Sem o produto ainda, a extensão abre o link no Chrome.

    O meli.la costuma levar a uma página /social/ do afiliado, e só o navegador chega ao produto:
    por isso todo link do Mercado Livre que o servidor não resolve vai para a extensão.
    None = o link não leva ao Mercado Livre (outra loja, rede social, etc.)."""
    if direct := ml_product_url(url):
        return direct, direct
    if is_other_store(url):
        return None
    ml_link = is_ml(url)
    hops = [url, *follow(url)]
    for hop in hops[1:]:
        if product := ml_product_url(hop):
            return product, product
        if is_other_store(hop):
            return None
        ml_link = ml_link or is_ml(hop)
    # meli.la de produto leva à página /social/ do afiliado, com o produto em destaque.
    page = next((h for h in reversed(hops) if is_social(h)), None)
    if page and (product := social(page)):
        return product, product
    return ("", url) if ml_link else None


def _store_items(db: Session, source: TelegramSource, message: Message, follow=follow_redirects,
                 social=fetch_social) -> list[TelegramItem]:
    items = []
    ml_found = False
    word = blocked_word(message.text, source.block_words)
    for link in message.links:
        if len(items) >= MAX_LINKS_PER_MESSAGE:
            break
        problem = ""
        if shopee.is_shopee(link):
            # Shopee: o servidor acha o produto e gera o SEU link pela API oficial (a extensão não abre).
            product_url = resolve_shopee(link)
            if product_url is None:
                problem = "Link da Shopee que não leva a um produto"
            elif not shopee.configured():
                problem = "Oferta da Shopee: faltam as chaves da API da Shopee no servidor (SHOPEE_APP_ID e SHOPEE_APP_SECRET)"
            open_url = product_url or link
        elif amazon.is_amazon(link):
            # Amazon (sem a API): o servidor monta o SEU link com a sua tag; a extensão lê o preço no Chrome.
            product_url = resolve_amazon(link)
            if product_url is None:
                problem = "Link da Amazon que não leva a um produto"
            elif not amazon.configured():
                problem = "Oferta da Amazon: falta a sua tag de Associados no servidor (AMAZON_TAG, ex.: seunome-20)"
            open_url = product_url or link
        else:
            resolved = resolve_link(link, follow, social)
            if resolved is None:
                continue
            product_url, open_url = resolved
        ml_found = True
        item = TelegramItem(source_id=source.id, message_id=message.id, text=message.text[:4000], link=open_url[:2048],
                            product_url=(product_url or "")[:2048], posted_at=message.posted_at)
        if word:
            item.status, item.detail = "skipped", f'Palavra bloqueada: "{word}"'
        elif problem:
            item.status, item.detail = "skipped", problem
        try:
            with db.begin_nested():
                db.add(item)
                db.flush()
        except IntegrityError:
            continue
        items.append(item)
    if not ml_found and message.links:
        # Nada some sem aviso: a mensagem aparece em "Mensagens recebidas" com o motivo.
        item = TelegramItem(source_id=source.id, message_id=message.id, text=message.text[:4000], link=message.links[0][:2048],
                            posted_at=message.posted_at, status="skipped",
                            detail="Sem link do Mercado Livre, da Shopee ou da Amazon (só ofertas dessas lojas são copiadas)")
        try:
            with db.begin_nested():
                db.add(item)
                db.flush()
        except IntegrityError:
            pass
    return items


def poll_source(db: Session, source: TelegramSource, *, follow=follow_redirects, reader=read_source) -> int:
    """Lê as mensagens novas do canal. Na primeira leitura só marca onde parou (não copia o histórico)."""
    source.last_checked_at = now()
    try:
        messages, title = reader(db, source, source.last_message_id)
    except tg.TelegramError as exc:
        source.last_error = str(exc)
        return 0
    source.last_error = ""
    if title:
        source.title = title[:200]
    if not messages:
        return 0
    newest = max(m.id for m in messages)
    if not source.last_message_id:
        source.last_message_id = newest
        source.last_result = "Primeira leitura: as mensagens antigas ficam de fora; as próximas serão copiadas"
        return 0
    fresh = [m for m in messages if m.id > source.last_message_id]
    with_links = sum(1 for m in fresh if m.links)
    source.last_message_id = max(newest, source.last_message_id)
    created = 0
    for message in fresh:
        for item in _store_items(db, source, message, follow):
            if item.status == "waiting":
                created += 1
                _queue_if_ready(db, item)
    source.last_result = f"{len(fresh)} mensagem(ns) nova(s), {with_links} com link, {created} oferta(s) para copiar"
    return created


def poll_due(db: Session, **kw) -> int:
    limit = now() - timedelta(minutes=POLL_MINUTES)
    # Grupos do WhatsApp são lidos pela extensão (whatsapp_due/ingest_whatsapp), não pelo servidor.
    rows = db.scalars(select(TelegramSource).where(TelegramSource.active.is_(True), TelegramSource.kind != "whatsapp"))
    total = 0
    for source in rows:
        checked = as_utc(source.last_checked_at)
        if checked and checked > limit:
            continue
        total += poll_source(db, source, **kw)
        db.commit()
    return total


# --- Grupos do WhatsApp como fonte (lidos pela extensão) ----------------------------------------

WHATSAPP_READ_MINUTES = 5     # cada grupo de origem é aberto no máximo a cada 5 min


def whatsapp_due(db: Session, owner_id: int) -> TelegramSource | None:
    """Próximo grupo do WhatsApp para a extensão ler. Marca a leitura na hora (vale como reserva)."""
    limit = now() - timedelta(minutes=WHATSAPP_READ_MINUTES)
    for source in db.scalars(select(TelegramSource).where(TelegramSource.owner_id == owner_id, TelegramSource.kind == "whatsapp",
                                                          TelegramSource.active.is_(True)).order_by(TelegramSource.id)):
        checked = as_utc(source.last_checked_at)
        if checked is None or checked <= limit:
            source.last_checked_at = now()
            return source
    return None


def message_key(raw_id: str) -> int:
    """Número estável a partir do identificador da mensagem do WhatsApp (texto)."""
    import hashlib
    return int(hashlib.sha1(raw_id.encode()).hexdigest()[:15], 16)


def whatsapp_time(stamp: str) -> datetime | None:
    """"14:32, 02/12/2026" (como o WhatsApp Web em português mostra) no horário de Brasília."""
    m = re.search(r"(\d{1,2}):(\d{2})(?:\s*([ap])\.?\s*m\.?)?,\s*(\d{1,2})/(\d{1,2})/(\d{2,4})", stamp or "", re.I)
    if not m:
        return None
    hour, minute, ampm, a, b, year = m.groups()
    hour, minute, a, b, year = int(hour), int(minute), int(a), int(b), int(year)
    if ampm:                          # WhatsApp em inglês: 2:32 PM, 12/2/2026 (mês/dia)
        hour = hour % 12 + (12 if ampm.lower() == "p" else 0)
        a, b = b, a
    year += 2000 if year < 100 else 0
    try:
        return datetime(year, b, a, hour, minute, tzinfo=TZ).astimezone(timezone.utc)
    except ValueError:
        return None


def ingest_whatsapp(db: Session, source: TelegramSource, messages: list[dict], *, follow=follow_redirects) -> int:
    """Mensagens lidas pela extensão no grupo de origem. Só valem as postadas depois que o grupo foi adicionado
    (o histórico fica de fora) e nas últimas horas. Quem postou não é guardado.

    Em grupos do WhatsApp, `last_message_id` guarda o horário (segundos) da última leitura concluída."""
    created_at = as_utc(source.created_at) or now()
    start = created_at.replace(second=0, microsecond=0)
    if source.last_message_id:
        previous = datetime.fromtimestamp(source.last_message_id, timezone.utc)
        start = max(start, previous - timedelta(minutes=3))
    start = max(start, now() - timedelta(hours=STALE_HOURS))
    total = new = no_time = links = 0
    for raw in messages:
        posted = whatsapp_time(raw.get("stamp", ""))
        if posted is None:
            no_time += 1
            continue
        if posted < start:
            continue
        new += 1
        text = (raw.get("text") or "")[:4000]
        message = Message(message_key(str(raw.get("id") or text)), text, links_in(text, list(raw.get("links") or [])), posted)
        links += bool(message.links)
        for item in _store_items(db, source, message, follow):
            if item.status == "waiting":
                total += 1
                _queue_if_ready(db, item)
    source.last_error = ""
    source.last_result = (f"{len(messages)} mensagem(ns) lida(s), {new} nova(s), {links} com link, {total} oferta(s) para copiar"
                          + (f". {no_time} sem horário reconhecido" if no_time else ""))
    source.last_message_id = int(now().timestamp())
    return total


# --- Agenda no WhatsApp --------------------------------------------------------------------------

def _source_pubs_today(db: Session, source: TelegramSource, group: str, at: datetime) -> tuple[int, datetime | None]:
    """Quantas ofertas deste canal o grupo recebeu hoje e o horário da última (enviada ou agendada)."""
    day_start = at.astimezone(TZ).replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
    ids: list[int] = []
    for raw in db.scalars(select(TelegramItem.publication_ids).where(TelegramItem.source_id == source.id,
                                                                    TelegramItem.status.in_(("queued", "ready")),
                                                                    TelegramItem.updated_at >= day_start)):
        ids += json.loads(raw or "[]")
    if not ids:
        return 0, None
    rows = list(db.scalars(select(Publication).where(Publication.id.in_(ids), Publication.group_name == group,
                                                     Publication.status != "cancelled")))
    times = [as_utc(p.scheduled_at or p.created_at) for p in rows]
    return len(rows), max(times) if times else None


def plan_time(source: TelegramSource, count_today: int, last: datetime | None, at: datetime,
              rng: random.Random | None = None) -> datetime | str:
    """Horário da próxima oferta do canal no grupo, ou o motivo de não agendar."""
    if count_today >= source.max_per_day:
        return f"Limite de {source.max_per_day} ofertas por dia deste canal no grupo"
    rng = rng or random
    when = at
    if last is not None:
        gap = timedelta(minutes=source.gap_minutes) + timedelta(seconds=rng.randint(0, max(0, source.gap_minutes) * 20))
        when = max(at, last + gap)
    local = when.astimezone(TZ)
    if local.hour < source.start_hour:
        return f"Fora do horário (envio a partir das {source.start_hour}h)"
    if local.hour >= source.end_hour or local.date() != at.astimezone(TZ).date():
        return f"Fora do horário (envio até as {source.end_hour}h)"
    return when


def queue_item(db: Session, item: TelegramItem, product: Product, rng: random.Random | None = None) -> None:
    """Cria as publicações do produto nos grupos do canal: aprovadas e no ritmo do canal."""
    source = db.get(TelegramSource, item.source_id)
    item.product_id = product.id
    if product.availability == "indisponível":
        item.status, item.detail = "skipped", "Produto esgotado ou anúncio pausado"
        return
    groups = groups_of(source)
    if not groups:
        item.status, item.detail = "skipped", "O canal não tem grupo do WhatsApp de destino"
        return
    if source.mode == "daily":
        # Como campanha: fica pronta e entra no próximo horário livre de cada grupo (dispatch_daily).
        item.status, item.detail = "ready", "Pronta: entra no próximo horário livre dos grupos (a melhor oferta primeiro)"
        item.publication_ids = item.publication_ids or "[]"
        return
    at = now()
    created, reasons = [], []
    require = approval_required(db)
    from app.publications.groups import is_paused
    for group in groups:
        if is_paused(db, group):
            reasons.append(f"{group}: grupo pausado na Fila")
            continue
        conflict = conflict_reason(db, product.id, group)
        if conflict:
            reasons.append(f"{group}: {'já está na fila' if conflict[0] == 'active' else 'enviado nas últimas 24 h'}")
            continue
        count, last = _source_pubs_today(db, source, group, at)
        when = plan_time(source, count, last, at, rng)
        if isinstance(when, str):
            reasons.append(f"{group}: {when}")
            continue
        publication = Publication(product_id=product.id, message=offer_text(db, product), group_name=group, approved_at=at,
                                  scheduled_at=when if when > at + timedelta(minutes=1) else None)
        publication.status = initial_status(publication, require)
        try:
            with db.begin_nested():
                db.add(publication)
                db.flush()
        except IntegrityError:
            reasons.append(f"{group}: já está na fila")
            continue
        created.append(publication)
    item.publication_ids = json.dumps([p.id for p in created])
    if created:
        item.status = "queued"
        parts = []
        for p in created:
            sched = as_utc(p.scheduled_at)
            parts.append(f"{p.group_name} às {sched.astimezone(TZ):%H:%M}" if sched else f"{p.group_name} agora")
        item.detail = "Na fila: " + ", ".join(parts) + (f". Fora: {'; '.join(reasons)}" if reasons else "")
    else:
        item.status, item.detail = "skipped", "; ".join(reasons)[:2000]


def find_product(db: Session, url: str) -> Product | None:
    """Produto já cadastrado com este endereço, mesmo que gravado com outro formato (com nome, parâmetros...)."""
    original = normalize_product_url(url)
    product = db.scalar(select(Product).where(Product.original_url == original))
    if product is not None:
        return product
    code = re.search(r"MLBU?-?(\d{6,})", url)
    if not code:
        return None
    for candidate in db.scalars(select(Product).where(Product.original_url.ilike(f"%{code.group(1)}%")).limit(20)):
        if ml_product_url(candidate.original_url) == url:
            return candidate
    return None


def _queue_if_ready(db: Session, item: TelegramItem) -> bool:
    """Produto já cadastrado e lido há pouco no Chrome: agenda sem esperar nova leitura."""
    if not item.product_url:
        return False
    product = find_product(db, item.product_url)
    captured = as_utc(product.captured_at) if product else None
    if not product or not product.title or not captured or captured < now() - timedelta(minutes=price_check_minutes()):
        return False
    queue_item(db, item, product)
    return True


# --- Modo "como campanha": distribui as ofertas do dia nos horários dos grupos ----------------------

DISPATCH_AHEAD_MINUTES = 10   # a publicação é criada até 10 min antes do horário (dá tempo de gerar o meli.la)


def _day_start(at: datetime) -> datetime:
    return at.astimezone(TZ).replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)


def _item_groups(db: Session, item: TelegramItem) -> set[str]:
    """Grupos que já receberam (ou vão receber) esta oferta."""
    ids = json.loads(item.publication_ids or "[]")
    if not ids:
        return set()
    return set(db.scalars(select(Publication.group_name).where(Publication.id.in_(ids))))


def _close_daily(db: Session, item: TelegramItem, reason: str) -> None:
    """Fim do dia (ou nada mais a fazer): fica "na fila" se saiu para algum grupo, senão é descartada."""
    done = _item_groups(db, item)
    if done:
        item.status = "queued"
        item.detail = f"Na fila: {', '.join(sorted(done))}." + (f" {reason}" if reason else "")
    else:
        item.status, item.detail = "skipped", reason or "Não coube na agenda do dia"


def offer_score(product: Product) -> int:
    """Ordem da distribuição: maior desconto primeiro (empate: a mais antiga do dia sai antes)."""
    from app.campaigns.service import discount
    return discount(product)


def dispatch_daily(db: Session, at: datetime | None = None) -> int:
    """Para cada grupo de destino dos canais "daily": se o próximo horário livre do grupo (agenda do grupo,
    a mesma das campanhas) chegou, coloca nele a melhor oferta pronta do dia que o grupo ainda não recebeu.
    Uma por grupo por rodada; o beat roda a cada minuto."""
    from app.searches.service import next_slots
    at = at or now()
    day_start = _day_start(at)
    ready = list(db.scalars(select(TelegramItem).where(TelegramItem.status == "ready")
                            .order_by(TelegramItem.created_at, TelegramItem.id)))
    if not ready:
        return 0
    by_id = {s.id: s for s in db.scalars(select(TelegramSource).where(
        TelegramSource.id.in_({i.source_id for i in ready})))}
    live: list[TelegramItem] = []
    for item in ready:
        source = by_id[item.source_id]
        if source.mode != "daily":
            # O canal voltou para "na hora": entra na fila agora, no ritmo do canal.
            product = db.get(Product, item.product_id) if item.product_id else None
            if product is not None:
                queue_item(db, item, product)
            else:
                item.status, item.detail = "waiting", ""
        elif as_utc(item.created_at) < day_start:
            _close_daily(db, item, "O dia acabou antes de sobrar horário nos grupos")
        elif source.active:
            live.append(item)
    groups: dict[str, list[TelegramItem]] = {}
    for item in live:
        for group in groups_of(by_id[item.source_id]):
            groups.setdefault(group, []).append(item)
    require = approval_required(db)
    created = 0
    from app.publications.groups import is_paused
    for group, items in groups.items():
        if is_paused(db, group):
            continue
        slots = next_slots(db, group, 1, start=at)
        if not slots or slots[0] > at + timedelta(minutes=DISPATCH_AHEAD_MINUTES):
            continue
        slot = slots[0]
        best, best_key = None, None
        per_source: dict[int, int] = {}
        for item in items:
            if group in _item_groups(db, item):
                continue
            source = by_id[item.source_id]
            if source.id not in per_source:
                per_source[source.id] = _source_pubs_today(db, source, group, at)[0]
            if per_source[source.id] >= source.max_per_day:
                continue
            product = db.get(Product, item.product_id) if item.product_id else None
            if product is None or product.availability == "indisponível":
                continue
            if conflict_reason(db, product.id, group):
                continue
            key = (offer_score(product), -as_utc(item.created_at).timestamp())
            if best_key is None or key > best_key:
                best, best_key = item, key
        if best is None:
            continue
        product = db.get(Product, best.product_id)
        publication = Publication(product_id=product.id, message=offer_text(db, product), group_name=group, approved_at=at,
                                  scheduled_at=slot if slot > at + timedelta(minutes=1) else None)
        publication.status = initial_status(publication, require)
        try:
            with db.begin_nested():
                db.add(publication)
                db.flush()
        except IntegrityError:
            continue
        best.publication_ids = json.dumps(json.loads(best.publication_ids or "[]") + [publication.id])
        best.updated_at = at
        created += 1
        _refresh_daily(db, best, by_id[best.source_id])
    for item in live:
        if item.status == "ready":
            _refresh_daily(db, item, by_id[item.source_id])
    return created


def _refresh_daily(db: Session, item: TelegramItem, source: TelegramSource) -> None:
    """Atualiza o resumo da oferta pronta; fecha quando todos os grupos já receberam ou não podem receber."""
    done = _item_groups(db, item)
    product = db.get(Product, item.product_id) if item.product_id else None
    blocked: dict[str, str] = {}
    pending: list[str] = []
    for group in groups_of(source):
        if group in done:
            continue
        if product is not None and (conflict := conflict_reason(db, product.id, group)):
            blocked[group] = "já está na fila" if conflict[0] == "active" else "enviado nas últimas 24 h"
        else:
            pending.append(group)
    blocked_text = "; ".join(f"{g}: {why}" for g, why in blocked.items())
    if product is not None and product.availability == "indisponível":
        _close_daily(db, item, "Produto esgotado ou anúncio pausado")
    elif not pending:
        _close_daily(db, item, f"Fora: {blocked_text}" if blocked else "")
    else:
        parts = [f"Esperando horário em: {', '.join(pending)}"]
        if done:
            parts.insert(0, f"Na fila: {', '.join(sorted(done))}")
        if blocked:
            parts.append(f"Fora: {blocked_text}")
        item.detail = ". ".join(parts)[:2000]


def daily_overview(db: Session, owner_id: int, at: datetime | None = None) -> list[dict]:
    from app.searches.service import group_schedule, next_slots
    at = at or now()
    day_start = _day_start(at)
    sources = list(db.scalars(select(TelegramSource).where(TelegramSource.owner_id == owner_id,
                                                           TelegramSource.mode == "daily")))
    out: dict[str, dict] = {}
    for source in sources:
        items = list(db.scalars(select(TelegramItem).where(TelegramItem.source_id == source.id,
                                                           TelegramItem.created_at >= day_start)))
        for group in groups_of(source):
            row = out.setdefault(group, {"group": group, "ready": 0, "queued_today": 0, "sources": []})
            row["sources"].append(source.title or source.channel)
            for item in items:
                if group in _item_groups(db, item):
                    row["queued_today"] += 1
                elif item.status == "ready":
                    row["ready"] += 1
    for group, row in out.items():
        schedule = group_schedule(db, group)
        slots = next_slots(db, group, 1, start=at)
        row.update(next_slot=slots[0] if slots else None, max_per_day=schedule.max_per_day, gap_minutes=schedule.gap_minutes,
                   start_hour=schedule.start_hour, end_hour=schedule.end_hour)
    return sorted(out.values(), key=lambda r: r["group"].casefold())


# --- Trabalho da extensão -------------------------------------------------------------------------

def next_due(db: Session, owner_id: int | None = None) -> TelegramItem | None:
    """Próximo link para a extensão abrir no Chrome (o mais antigo primeiro), só dos canais do dono."""
    at = now()
    for item in db.scalars(select(TelegramItem).where(TelegramItem.status == "capturing",
                                                      TelegramItem.updated_at < at - timedelta(minutes=LEASE_MINUTES))):
        item.status = "waiting" if item.attempts < MAX_ATTEMPTS else "failed"
        item.detail = item.detail or "A leitura no Chrome não respondeu"
    for item in db.scalars(select(TelegramItem).where(TelegramItem.status == "waiting",
                                                      TelegramItem.created_at < at - timedelta(hours=STALE_HOURS))):
        item.status, item.detail = "skipped", f"Oferta com mais de {STALE_HOURS} h sem leitura no Chrome"
    active = select(TelegramSource.id).where(TelegramSource.active.is_(True))
    if owner_id is not None:
        active = active.where(TelegramSource.owner_id == owner_id)
    item = db.scalar(select(TelegramItem).where(TelegramItem.status == "waiting", TelegramItem.source_id.in_(active),
                                                ~TelegramItem.product_url.startswith(SHOPEE_PREFIX))
                     .order_by(TelegramItem.created_at, TelegramItem.id).limit(1).with_for_update(skip_locked=True))
    if item is None:
        return None
    item.status = "capturing"
    item.attempts += 1
    item.updated_at = at
    return item


def apply_capture(db: Session, item: TelegramItem, data, rng: random.Random | None = None, social=fetch_social) -> None:
    """A extensão abriu o link e leu o produto: cadastra (ou atualiza) e agenda nos grupos."""
    from app.products.service import apply_capture as save_capture
    from app.products.sources import marketplace_of
    url = item.product_url or ml_product_url(getattr(data, "canonical_url", "") or "") or ml_product_url(data.page_url or "")
    if not url and is_social(data.page_url or ""):
        # O Chrome parou na página do afiliado: o produto compartilhado é o card em destaque.
        url = social(data.page_url)
        if url:
            item.product_url = url
            item.link = url
            item.status, item.detail = "waiting", "Produto achado na página do afiliado; lendo de novo no Chrome"
            item.attempts = max(0, item.attempts - 1)
            return
    if not url:
        where = getattr(data, "page_url", "") or ""
        item.status, item.detail = "skipped", ("O link abriu a vitrine do afiliado, não um produto" if "/social/" in where
                                               else "O link não leva a uma página de produto da loja") + (f" ({where[:400]})" if where else "")
        return
    item.product_url = url
    original = normalize_product_url(url)
    product = find_product(db, url)
    if product is None:
        # Sem link de afiliado ainda: o seu meli.la é gerado no seu Chrome antes do envio (nunca o do canal).
        product = Product(original_url=original, affiliate_url=original, marketplace=marketplace_of(original),
                          category="", notes="Veio do Telegram", status="processing")
        db.add(product)
        db.flush()
    if amazon.product_url(url) and not amazon.is_affiliate_link(product.affiliate_url):
        # Amazon: o link é o do produto com a SUA tag (formato oficial dos Associados), nunca o de quem postou.
        product.affiliate_url = amazon.affiliate_link(url) or product.affiliate_url
    data.affiliate_link = ""   # nunca grava o link que a página abriu (pode ser o do outro afiliado)
    save_capture(db, product, data)
    if not product.title:
        item.status, item.detail = "failed", "A página não mostrou o nome do produto"
        return
    queue_item(db, item, product, rng)


SHOPEE_PREFIX = "https://shopee.com.br/product/"


def process_shopee(db: Session, post=None, limit: int = 10) -> int:
    """Ofertas da Shopee esperando: lê o produto e gera o SEU link pela API oficial, depois agenda nos grupos."""
    from app.stores.service import shopee_product
    if not shopee.configured():
        return 0
    at = now()
    rows = list(db.scalars(select(TelegramItem).where(TelegramItem.status == "waiting",
                                                      TelegramItem.product_url.startswith(SHOPEE_PREFIX))
                           .order_by(TelegramItem.created_at, TelegramItem.id).limit(limit)))
    done = 0
    for item in rows:
        if as_utc(item.created_at) < at - timedelta(hours=STALE_HOURS):
            item.status, item.detail = "skipped", f"Oferta com mais de {STALE_HOURS} h sem leitura na API da Shopee"
            continue
        item.attempts += 1
        try:
            with db.begin_nested():
                product = shopee_product(db, item.product_url, post)
        except shopee.ShopeeError as exc:
            capture_failed(item, str(exc))
            continue
        if not product.title:
            item.status, item.detail = "failed", "A API da Shopee não trouxe o nome do produto"
            continue
        if product.availability == "indisponível":
            item.product_id = product.id
            item.status, item.detail = "skipped", "Produto esgotado ou fora do programa de afiliados da Shopee"
            continue
        queue_item(db, item, product)
        done += 1
    return done


def capture_failed(item: TelegramItem, error: str) -> None:
    item.detail = error[:2000]
    item.status = "failed" if item.attempts >= MAX_ATTEMPTS else "waiting"


def counts_by_status(db: Session, source_ids: list[int]) -> dict[int, dict[str, int]]:
    out: dict[int, dict[str, int]] = {}
    if not source_ids:
        return out
    since = now() - timedelta(hours=24)
    rows = db.execute(select(TelegramItem.source_id, TelegramItem.status, func.count())
                      .where(TelegramItem.source_id.in_(source_ids), TelegramItem.created_at >= since)
                      .group_by(TelegramItem.source_id, TelegramItem.status))
    for sid, status, n in rows:
        out.setdefault(sid, {})[status] = n
    return out
