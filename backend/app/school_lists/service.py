"""Regras das listas escolares: dados das opções, totais e a página de orçamento para os pais.

As funções de cima são puras (sem banco) para serem testadas sozinhas.
"""
import html
import logging
import json
import os
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session
from app.models.product import Product
from app.models.school import SchoolItemSearch, SchoolList, SchoolListItem, SchoolListOption, SchoolVisitor
from app.models.search import Listing
from app.products.urls import normalize_product_url
from app.publications.messages import clean_coupon
from app.school_lists import matching, quantity

logger = logging.getLogger(__name__)

SECTIONS = ("coletivo", "individual")
DEFAULT_LABELS = ("Econômica", "Equilibrada", "Premium")     # nomes antigos: hoje aparecem como "Opção N"
# Coletivo: até 3 opções. Individual: os pais escolhem, então até 8. Todas se chamam "Opção 1, 2…".
MAX_SLOTS = {"coletivo": 3, "individual": 8}


def max_slots(section: str) -> int:
    return MAX_SLOTS.get(section, 3)


def slot_label(section: str, slot: int, label: str = "") -> str:
    """Nome da opção: o que você digitou, ou "Opção N". Os nomes antigos (Econômica, Equilibrada, Premium) viram "Opção N"."""
    label = (label or "").strip()
    return label if label and label not in DEFAULT_LABELS else f"Opção {slot + 1}"
CLAIM_MINUTES = 10
SEARCH_LEASE_MINUTES = 10
AUTO_SLOTS = 3                              # o piloto automático cuida das opções 1 a 3 de cada item
STALL_MINUTES = 10                         # buscas na fila e nada pego pela extensão há 10 min: aviso no painel
AUTO_GAP = timedelta(seconds=90)            # intervalo entre as buscas do piloto automático
ERROR_BACKOFF = timedelta(hours=2)          # conferência que falhou só volta depois de 2 h
UNAVAILABLE = "indisponível"
_CATALOG = re.compile(r"/p/(MLB\d+)", re.I)
_LISTING = re.compile(r"MLB-?U?(\d{6,})", re.I)
_AFFILIATE = re.compile(r"^https://(meli\.la|(www\.)?mercadolivre\.com(\.br)?/sec)/", re.I)


def slugify(text: str) -> str:
    plain = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", plain).strip("-")


def grade_order(grade: str) -> tuple:
    """Ordem da escola: Maternal, Períodos e Anos, cada um pelo número (II antes de III, 2º antes de 10º)."""
    text = matching.plain(grade)
    roman = {"i": 1, "ii": 2, "iii": 3, "iv": 4, "v": 5}
    number = re.search(r"(\d+)", text)
    n = int(number.group(1)) if number else next((v for k, v in sorted(roman.items(), key=lambda kv: -len(kv[0]))
                                                  if re.search(rf"\b{k}\b", text)), 0)
    stage = 0 if "maternal" in text or "bercario" in text else 1 if "periodo" in text else 2 if "ano" in text else 3
    return stage, n, text


def school_slug(school_list) -> str:
    return slugify(school_list.school) or "escola"


def grade_slug(school_list) -> str:
    return slugify(f"{school_list.grade} {school_list.year}") or str(school_list.id)


def turmas_of(school_list) -> list[str]:
    try:
        value = json.loads(school_list.turmas or "[]")
    except ValueError:
        value = []
    return [str(t).strip()[:60] for t in value if str(t).strip()]


def clean_turmas(values: list[str]) -> str:
    seen, out = set(), []
    for value in values:
        name = " ".join(str(value).split())[:60]
        if name and name.lower() not in seen:
            seen.add(name.lower()); out.append(name)
    return json.dumps(out[:30], ensure_ascii=False)


def public_base() -> str:
    return os.getenv("APP_PUBLIC_URL", "http://localhost:8000").rstrip("/")


def now() -> datetime:
    return datetime.now(timezone.utc)


def aware(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def catalog_id(url: str) -> str:
    """Código do produto de catálogo do Mercado Livre (/p/MLB…): é o mesmo para todos os vendedores."""
    match = _CATALOG.search(url or "")
    return match.group(1).upper() if match else ""


def ml_id(url: str) -> str:
    """Código público do produto no Mercado Livre (catálogo /p/MLB… ou anúncio MLB-…)."""
    found = catalog_id(url)
    if found:
        return found
    match = _LISTING.search(url or "")
    return f"MLB{match.group(1)}" if match else (url or "")[:200]


def is_affiliate_link(url: str) -> bool:
    return bool(_AFFILIATE.match((url or "").strip()))


def buy_link(product: Product) -> str:
    """Link que vai para os pais: o de afiliado quando existe e abre o produto, senão o link comum."""
    ok = is_affiliate_link(product.affiliate_url) and product.affiliate_ok is not False
    return product.affiliate_url if ok else product.original_url


def is_unavailable(product: Product) -> bool:
    return (product.availability or "").startswith(UNAVAILABLE)


def effective_price(option: dict) -> float | None:
    """Preço que todos pagam: o do cartão quando o preço em destaque depende de Pix ou Mercado Pago."""
    price, regular = option.get("price"), option.get("regular_price")
    if price is None or price <= 0:
        return None                     # R$ 0,00 é leitura errada: a opção fica sem preço (fora da página e do total)
    return regular if regular and regular > price else price


def payment_kind(note: str) -> str:
    text = (note or "").lower()
    return "mp" if "mercado pago" in text else ("pix" if "pix" in text else "other")


def condition_label(option: dict) -> str:
    """Condição do preço menor ("no Pix", "com Mercado Pago"), quando ele é diferente do preço normal."""
    if effective_price(option) == option.get("price"):
        return ""
    conditions = [c for c in (option.get("price_conditions") or "").split(" · ") if c]
    return option.get("price_note") or (conditions[0] if conditions else "com desconto no pagamento")


def parse_lines(text: str) -> list[dict]:
    """Itens colados como texto, um por linha. "2 - Cola branca 90 g" ou "Cola branca 90 g | 2 unidades".

    O que vem depois de "|" (ou o número do começo) vira o "como a escola pede".
    """
    items = []
    for raw in (text or "").splitlines():
        line = raw.strip().strip("•*-–·").strip()
        if not line:
            continue
        requested = ""
        if "|" in line:
            line, requested = (part.strip() for part in line.split("|", 1))
        else:
            match = re.match(r"^(\d{1,4})\s*(?:[-–x)]|un\.?|unid\.?)?\s+(.+)$", line, re.I)
            if match:
                requested, line = match.group(1), match.group(2).strip()
        if line:
            items.append({"name": line[:300], "requested": requested[:120]})
    return items


def option_price(option: dict) -> float | None:
    price = None if option.get("unavailable") else effective_price(option)
    return None if price is None else round(price * max(1, option.get("buy_qty") or 1), 2)


def totals(items: list[dict]) -> dict:
    """Total da lista em cada faixa (opção mais barata, a do meio/padrão e a mais cara) por seção."""
    out = {s: {"min": 0.0, "max": 0.0, "items": 0, "priced": 0} for s in SECTIONS}
    for item in items:
        bucket = out.setdefault(item["section"], {"min": 0.0, "max": 0.0, "items": 0, "priced": 0})
        bucket["items"] += 1
        prices = [p for p in (option_price(o) for o in item["options"]) if p is not None]
        if prices:
            bucket["priced"] += 1
            bucket["min"] = round(bucket["min"] + min(prices), 2)
            bucket["max"] = round(bucket["max"] + max(prices), 2)
    return out


# ---------------------------------------------------------------- banco

def buy_plan(option: SchoolListOption, product: Product, item: SchoolListItem | None) -> tuple[int, quantity.Plan | None]:
    """Quantidade a comprar: a calculada pelo pedido da escola e pela embalagem do anúncio (se for automática e
    der para calcular) ou a que você digitou."""
    try:
        plan = quantity.plan(quantity.need(item.name, item.requested), product.title or "") if item is not None else None
    except (ArithmeticError, ValueError, TypeError):
        # Um texto estranho no pedido ou no anúncio nunca derruba a lista: vale a quantidade digitada.
        logger.exception("Quantidade não calculada (item %s, produto %s)", getattr(item, "id", None), product.id)
        plan = None
    if option.qty_auto is not False and plan is not None:
        return plan.qty, plan
    return max(1, option.buy_qty or 1), plan


def option_read(option: SchoolListOption, product: Product, item: SchoolListItem | None = None) -> dict:
    qty, plan = buy_plan(option, product, item)
    return {
        "slot": option.slot, "label": slot_label(item.section if item is not None else "coletivo", option.slot, option.label), "buy_qty": qty,
        "qty_auto": option.qty_auto is not False, "auto_qty": plan.qty if plan else None, "qty_note": plan.note if plan else "",
        "watch": option.watch, "last_error": option.last_error or "", "auto": bool(option.auto),
        "product_id": product.id, "title": product.title, "status": product.status,
        "price": product.price, "original_price": product.original_price, "price_note": product.price_note or "",
        "regular_price": product.regular_price, "price_conditions": product.price_conditions or "",
        "coupon": clean_coupon(getattr(product, "coupon", "")),
        "unavailable": is_unavailable(product), "affiliate_ok": product.affiliate_ok,
        "store": product.store, "image_url": product.image_url, "image_source_url": product.image_source_url or "",
        "original_url": product.original_url, "affiliate_url": product.affiliate_url,
        "has_affiliate_link": is_affiliate_link(product.affiliate_url), "catalog_id": catalog_id(product.original_url),
        "captured_at": aware(product.captured_at).isoformat() if product.captured_at else None,
    }


def list_detail(db: Session, school_list: SchoolList) -> dict:
    items = list(db.scalars(select(SchoolListItem).where(SchoolListItem.list_id == school_list.id)
                            .order_by(SchoolListItem.section, SchoolListItem.position, SchoolListItem.id)))
    ids = [i.id for i in items]
    rows = db.execute(select(SchoolListOption, Product).join(Product, Product.id == SchoolListOption.product_id)
                      .where(SchoolListOption.item_id.in_(ids)).order_by(SchoolListOption.slot)).all() if ids else []
    by_item: dict[int, list[dict]] = {}
    item_of = {i.id: i for i in items}
    for option, product in rows:
        by_item.setdefault(option.item_id, []).append(option_read(option, product, item_of.get(option.item_id)))
    searches = latest_searches(db, ids)
    same = same_index(db, school_list.owner_id)
    out_items = []
    for i in items:
        options = by_item.get(i.id, [])
        twins = [t for t in same.get(item_key(i), []) if t["item_id"] != i.id]
        out_items.append({"id": i.id, "section": i.section, "name": i.name, "requested": i.requested, "color": i.color,
                          "position": i.position, "options": options, "search": search_view(searches.get(i.id), i, options),
                          "linked": i.linked is not False, "max_options": max_slots(i.section), "same": twins})
    captured = [o["captured_at"] for i in out_items for o in i["options"] if o["captured_at"]]
    return {"id": school_list.id, "school": school_list.school, "grade": school_list.grade, "year": school_list.year,
            "notes": school_list.notes, "refresh_hours": school_list.refresh_hours, "items": out_items,
            "refresh_times": format_refresh_times(school_refresh_times(db)),
            "public": bool(school_list.public), "turmas": turmas_of(school_list), "contact": school_list.contact or "",
            "public_url": f"{public_base()}/escolas/{school_slug(school_list)}",
            "page_url": f"{public_base()}/escolas/{school_slug(school_list)}/{grade_slug(school_list)}",
            "totals": totals(out_items), "oldest_capture": min(captured) if captured else None,
            "missing_links": sum(1 for i in out_items for o in i["options"] if not o["has_affiliate_link"]),
            "broken_links": sum(1 for i in out_items for o in i["options"] if o["has_affiliate_link"] and o["affiliate_ok"] is False),
            "unavailable": sum(1 for i in out_items for o in i["options"] if o["unavailable"]),
            # Preço R$ 0,00 ou nunca lido: fica fora da página dos pais até uma leitura boa.
            "no_price": sum(1 for i in out_items for o in i["options"] if not o["unavailable"] and effective_price(o) is None),
            "suggestions": sum(1 for i in out_items if i["search"] and (any(i["search"]["slots"].values()) or i["search"]["cheaper"])),
            "empty_items": sum(1 for i in out_items if not i["options"]),
            "visitors": db.scalar(select(func.count()).select_from(SchoolVisitor).where(SchoolVisitor.list_id == school_list.id)) or 0}


BRASILIA = timezone(timedelta(hours=-3))


def parse_refresh_times(text: str | None) -> list[tuple[int, int]]:
    """Horários da conferência: "6, 11, 16" ou "06:00 11h30 16". Inválidos são ignorados; sem repetidos, em ordem."""
    out = set()
    for part in re.split(r"[,;\s]+", text or ""):
        match = re.fullmatch(r"(\d{1,2})(?:[:h](\d{2})?)?h?", part.strip().lower())
        if match:
            hour, minute = int(match.group(1)), int(match.group(2) or 0)
            if 0 <= hour <= 23 and 0 <= minute <= 59:
                out.add((hour, minute))
    return sorted(out)


def format_refresh_times(times: list[tuple[int, int]]) -> str:
    return ", ".join(f"{h}h" if not m else f"{h}h{m:02d}" for h, m in times)


def last_round(moment: datetime, times: list[tuple[int, int]]) -> datetime | None:
    """Início da rodada de conferência mais recente (hoje ou ontem), no horário de Brasília."""
    if not times:
        return None
    local = moment.astimezone(BRASILIA)
    starts = [local.replace(hour=h, minute=m, second=0, microsecond=0) - timedelta(days=d) for d in (0, 1) for h, m in times]
    return max(s for s in starts if s <= local)


def school_refresh_times(db: Session) -> list[tuple[int, int]]:
    from app.models.automation import AutomationRule
    text = db.scalar(select(AutomationRule.school_refresh_times).order_by(AutomationRule.id).limit(1))
    return parse_refresh_times(text)


def next_refresh(db: Session, owner_id: int, times: list[tuple[int, int]] | None = None) -> Product | None:
    """O próximo produto das listas deste perfil com preço vencido, reservado por alguns minutos.
    Com horários fixos (6h, 11h, 16h…), vence tudo que foi lido antes do início da última rodada;
    sem horários, vale o intervalo em horas de cada lista."""
    moment = now()
    round_start = last_round(moment, times or [])
    candidates = db.execute(
        select(SchoolListOption, Product, SchoolList.refresh_hours)
        .join(SchoolListItem, SchoolListItem.id == SchoolListOption.item_id)
        .join(SchoolList, SchoolList.id == SchoolListItem.list_id)
        .join(Product, Product.id == SchoolListOption.product_id)
        .where(SchoolList.owner_id == owner_id, SchoolListOption.watch.is_(True),
               or_(SchoolListOption.refresh_claimed_at.is_(None),
                   SchoolListOption.refresh_claimed_at < moment - timedelta(minutes=CLAIM_MINUTES)))
        .order_by(Product.captured_at.asc().nullsfirst(), Product.id)).all()
    for option, product, hours in candidates:
        captured = aware(product.captured_at)
        due_before = round_start if round_start is not None else moment - timedelta(hours=max(1, hours or 12))
        if captured is None or captured < due_before:
            for other in db.scalars(select(SchoolListOption).where(SchoolListOption.product_id == product.id)):
                other.refresh_claimed_at = moment
            db.commit()
            return product
    return None


def finish_refresh(db: Session, product_id: int, error: str = "", link_ok: bool | None = None,
                   unavailable: bool = False) -> None:
    """Fim da conferência de um produto. Nada sai da lista: com erro, o último preço continua e a próxima
    tentativa espera 2 h; indisponível some da página dos pais e dispara a busca de um substituto."""
    moment = now()
    product = db.get(Product, product_id)
    options = list(db.scalars(select(SchoolListOption).where(SchoolListOption.product_id == product_id)))
    for option in options:
        # A reserva vence CLAIM_MINUTES depois da data gravada: com erro, empurra para daqui a 2 h.
        option.refresh_claimed_at = moment + ERROR_BACKOFF - timedelta(minutes=CLAIM_MINUTES) if error else None
        option.last_error = error[:500]
    if product is not None:
        if link_ok is not None:
            product.affiliate_ok, product.affiliate_checked_at = link_ok, moment
        if unavailable:
            product.availability = UNAVAILABLE
            for option in options:
                item = db.get(SchoolListItem, option.item_id)
                school_list = db.get(SchoolList, item.list_id) if item else None
                if item and school_list and not _searched_recently(db, item.id, timedelta(hours=24), "indisponivel"):
                    queue_search(db, item, school_list.owner_id, reason="indisponivel")
    db.commit()


# ---------------------------------------------------------------- produtos compartilhados

def owner_options(db: Session, owner_id: int, product_id: int) -> list[SchoolListOption]:
    return list(db.scalars(select(SchoolListOption).join(SchoolListItem, SchoolListItem.id == SchoolListOption.item_id)
                           .join(SchoolList, SchoolList.id == SchoolListItem.list_id)
                           .where(SchoolList.owner_id == owner_id, SchoolListOption.product_id == product_id)))


def shared_products(db: Session, owner_id: int) -> list[dict]:
    """Cada produto das listas uma vez só: preços, última leitura e onde é usado.
    Uma leitura atualiza todas as listas que usam o produto."""
    rows = db.execute(select(SchoolListOption, SchoolListItem, SchoolList, Product)
                      .join(SchoolListItem, SchoolListItem.id == SchoolListOption.item_id)
                      .join(SchoolList, SchoolList.id == SchoolListItem.list_id)
                      .join(Product, Product.id == SchoolListOption.product_id)
                      .where(SchoolList.owner_id == owner_id)
                      .order_by(SchoolList.school, SchoolList.grade, SchoolListItem.position, SchoolListOption.slot)).all()
    out: dict[int, dict] = {}
    for option, item, school_list, product in rows:
        entry = out.get(product.id)
        if entry is None:
            entry = option_read(option, product)
            for key in ("slot", "label", "buy_qty", "qty_auto", "auto_qty", "qty_note", "watch"):
                entry.pop(key, None)
            entry["uses"] = []
            entry["errors"] = []
            out[product.id] = entry
        entry["uses"].append({"list_id": school_list.id, "school": school_list.school, "grade": school_list.grade,
                              "year": school_list.year, "item_id": item.id, "item_name": item.name,
                              "slot": option.slot, "label": slot_label(item.section, option.slot, option.label)})
        if option.last_error and option.last_error not in entry["errors"]:
            entry["errors"].append(option.last_error)
    # Primeiro o que precisa de atenção: indisponível, com erro, nunca lido e a leitura mais antiga.
    return sorted(out.values(), key=lambda p: (not p["unavailable"], not p["errors"], p["captured_at"] is not None,
                                               p["captured_at"] or "", p["title"] or ""))


# ---------------------------------------------------------------- itens iguais em várias listas

def item_key(item) -> str:
    """Itens iguais: mesmo nome e mesma cor (sem acento nem maiúsculas). Quantidade e seção podem mudar."""
    return f"{matching.plain(item.name)}|{matching.plain(item.color)}"


def same_index(db: Session, owner_id: int) -> dict[str, list[dict]]:
    """Todos os itens do dono agrupados por item_key, com a lista de cada um e quantas opções têm."""
    counts = dict(db.execute(select(SchoolListOption.item_id, func.count()).join(SchoolListItem, SchoolListItem.id == SchoolListOption.item_id)
                             .join(SchoolList, SchoolList.id == SchoolListItem.list_id).where(SchoolList.owner_id == owner_id)
                             .group_by(SchoolListOption.item_id)).all())
    out: dict[str, list[dict]] = {}
    for item, school_list in db.execute(select(SchoolListItem, SchoolList).join(SchoolList, SchoolList.id == SchoolListItem.list_id)
                                        .where(SchoolList.owner_id == owner_id).order_by(SchoolList.year.desc(), SchoolList.grade)):
        out.setdefault(item_key(item), []).append({
            "item_id": item.id, "list_id": school_list.id, "school": school_list.school, "grade": school_list.grade,
            "year": school_list.year, "section": item.section, "linked": item.linked is not False, "options": counts.get(item.id, 0)})
    return out


def linked_twins(db: Session, item: SchoolListItem) -> list[SchoolListItem]:
    """Os iguais que editam junto com este item (os dois com "Editar junto" ligado)."""
    if item.linked is False:
        return []
    owner = db.scalar(select(SchoolList.owner_id).where(SchoolList.id == item.list_id))
    key = item_key(item)
    rows = db.scalars(select(SchoolListItem).join(SchoolList, SchoolList.id == SchoolListItem.list_id)
                      .where(SchoolList.owner_id == owner, SchoolListItem.id != item.id, SchoolListItem.linked.is_not(False)))
    return [t for t in rows if item_key(t) == key]


def _option_at(db: Session, item_id: int, slot: int) -> SchoolListOption | None:
    return db.scalar(select(SchoolListOption).where(SchoolListOption.item_id == item_id, SchoolListOption.slot == slot))


def spread_option(db: Session, item: SchoolListItem, slot: int) -> int:
    """Copia a opção deste item (produto, nome e conferência) para os iguais. A quantidade é de cada lista:
    a digitada à mão continua; a automática segue o pedido de cada escola."""
    source = _option_at(db, item.id, slot)
    if source is None:
        return 0
    product = db.get(Product, source.product_id)
    done = 0
    for twin in linked_twins(db, item):
        if slot >= max_slots(twin.section):
            continue
        current = _option_at(db, twin.id, slot)
        manual = current.buy_qty if current is not None and current.qty_auto is False else None
        label = source.label if source.label not in DEFAULT_LABELS and not source.label.startswith("Opção ") else ""
        set_option(db, twin, slot, product, label, manual, source.watch, bool(source.auto))
        done += 1
    return done


def spread_removal(db: Session, item: SchoolListItem, slot: int, product_id: int) -> int:
    """Tira a opção dos iguais só onde ela é o mesmo produto (uma escolha diferente lá fica)."""
    done = 0
    for twin in linked_twins(db, item):
        current = _option_at(db, twin.id, slot)
        if current is not None and current.product_id == product_id:
            db.delete(current); done += 1
    db.flush()
    return done


def copy_from_twin(db: Session, item: SchoolListItem) -> int:
    """Item novo ou vazio: traz as opções do igual com mais opções."""
    best, best_rows = None, []
    for twin in linked_twins(db, item) or []:
        rows = list(db.scalars(select(SchoolListOption).where(SchoolListOption.item_id == twin.id).order_by(SchoolListOption.slot)))
        if len(rows) > len(best_rows):
            best, best_rows = twin, rows
    done = 0
    for row in best_rows:
        if row.slot < max_slots(item.section):
            label = row.label if row.label not in DEFAULT_LABELS and not row.label.startswith("Opção ") else ""
            set_option(db, item, row.slot, db.get(Product, row.product_id), label, None, row.watch, bool(row.auto))
            done += 1
    return done


# ---------------------------------------------------------------- busca de equivalentes

def set_option(db: Session, item: SchoolListItem, slot: int, product: Product, label: str = "",
               buy_qty: int | None = None, watch: bool = True, auto: bool = False) -> SchoolListOption:
    """auto=False: escolhida por você (fixada; o piloto automático não troca)."""
    option = db.scalar(select(SchoolListOption).where(SchoolListOption.item_id == item.id, SchoolListOption.slot == slot))
    if option is None:
        option = SchoolListOption(item_id=item.id, slot=slot, product_id=product.id)
        db.add(option)
    # Sem quantidade: automática (pedido da escola x embalagem do anúncio). Enquanto o anúncio não foi lido,
    # vale a quantidade das outras opções do item.
    option.qty_auto = buy_qty is None
    if buy_qty is None:
        buy_qty = db.scalar(select(SchoolListOption.buy_qty).where(SchoolListOption.item_id == item.id,
                                                                   SchoolListOption.slot != slot).limit(1)) or 1
    option.product_id, option.label = product.id, slot_label(item.section, slot, label)
    option.buy_qty, option.watch, option.last_error, option.refresh_claimed_at = buy_qty, watch, "", None
    option.auto = auto
    db.flush()
    return option


def _searched_recently(db: Session, item_id: int, window: timedelta, reason: str) -> bool:
    return db.scalar(select(func.count()).select_from(SchoolItemSearch).where(
        SchoolItemSearch.item_id == item_id, SchoolItemSearch.reason == reason,
        SchoolItemSearch.created_at > now() - window)) > 0


def queue_search(db: Session, item: SchoolListItem, owner_id: int, reference_product_id: int | None = None,
                 reason: str = "manual") -> SchoolItemSearch:
    """Põe a busca do item na fila da extensão (uma por vez por item)."""
    active = db.scalar(select(SchoolItemSearch).where(SchoolItemSearch.item_id == item.id,
                                                      SchoolItemSearch.status.in_(("queued", "running")))
                       .order_by(SchoolItemSearch.id.desc()).limit(1))
    if active is not None:
        if active.status == "queued" and reference_product_id:
            active.reference_product_id = reference_product_id
        if active.status == "queued" and reason == "indisponivel":
            active.reason = reason
        return active
    search = SchoolItemSearch(owner_id=owner_id, item_id=item.id, reference_product_id=reference_product_id,
                              reason=reason, status="queued", created_at=now())
    db.add(search); db.flush()
    return search


def _reference(db: Session, search: SchoolItemSearch, item: SchoolListItem) -> Product | None:
    product = db.get(Product, search.reference_product_id) if search.reference_product_id else None
    if product is not None and product.title:
        return product
    for candidate in db.scalars(select(Product).join(SchoolListOption, SchoolListOption.product_id == Product.id)
                                .where(SchoolListOption.item_id == item.id).order_by(SchoolListOption.slot)):
        if candidate.title:
            return candidate
    return product


def next_search(db: Session, owner_id: int) -> tuple[SchoolItemSearch, list[dict]] | None:
    """Para a extensão: a busca mais antiga na fila (ou presa há mais de 10 min), com as páginas a ler."""
    moment = now()
    stale = moment - timedelta(minutes=SEARCH_LEASE_MINUTES)
    rows = db.scalars(select(SchoolItemSearch).where(
        SchoolItemSearch.owner_id == owner_id,
        (SchoolItemSearch.status == "queued") | ((SchoolItemSearch.status == "running") & (SchoolItemSearch.started_at < stale)))
        .order_by(case((SchoolItemSearch.reason == "auto", 1), else_=0), SchoolItemSearch.created_at, SchoolItemSearch.id))
    # As buscas do piloto automático esperam AUTO_GAP entre elas: as outras buscas do Autopost também rodam.
    last_auto = aware(db.scalar(select(func.max(SchoolItemSearch.finished_at)).where(
        SchoolItemSearch.owner_id == owner_id, SchoolItemSearch.reason == "auto")))
    auto_waits = last_auto is not None and last_auto > moment - AUTO_GAP
    for search in rows:
        if search.reason == "auto" and auto_waits:
            break
        item = db.get(SchoolListItem, search.item_id)
        if item is None:
            search.status, search.error = "failed", "Item excluído."
            continue
        reference = _reference(db, search, item)
        # Produto acabou de entrar e ainda não foi lido: espera a leitura (até 3 min) para usar o nome dele.
        if reference is not None and not reference.title and aware(search.created_at) > moment - timedelta(minutes=3):
            continue
        terms = matching.build_terms(item.name, item.color, reference.title if reference else "")
        if not terms:
            search.status, search.error, search.finished_at = "failed", "Item sem nome para buscar.", moment
            continue
        search.terms = json.dumps(terms, ensure_ascii=False)
        search.status, search.started_at = "running", moment
        db.commit()
        return search, terms
    db.commit()
    return None


def _snapshot(listing: Listing) -> dict:
    return {"listing_id": listing.id, "external_id": listing.external_id, "url": normalize_product_url(listing.url),
            "link": listing.url, "title": listing.title, "price": listing.price, "original_price": listing.original_price,
            "price_note": listing.price_note or "", "regular_price": listing.regular_price,
            "image_url": listing.image_url, "seller": listing.seller,
            "rating": listing.rating, "sold": listing.sold, "official_store": bool(listing.official_store),
            "fulfillment": bool(listing.fulfillment), "free_shipping": bool(listing.free_shipping),
            "catalog_product_id": listing.catalog_product_id}


def _dismissed(item: SchoolListItem) -> set[str]:
    try:
        return set(json.loads(item.dismissed or "[]"))
    except ValueError:
        return set()


def receive_search(db: Session, search: SchoolItemSearch, items: list[dict], error: str = "") -> SchoolItemSearch:
    """Resultados lidos pela extensão: confere cada anúncio contra o item e escolhe as sugestões."""
    from app.campaigns.search_service import suspicious_term
    from app.searches.service import upsert_listing
    item = db.get(SchoolListItem, search.item_id)
    moment = now()
    if item is None:
        search.status, search.error, search.finished_at = "failed", "Item excluído.", moment
        db.commit()
        return search
    seen, candidates, listings = set(), [], []
    dismissed = _dismissed(item)
    for raw in items:
        saved = upsert_listing(db, raw, status="campaign")       # fora da tela Achados
        if saved is None or saved[0].id in seen:
            continue
        seen.add(saved[0].id)
        listings.append(saved[0])
        if saved[0].external_id not in dismissed and (saved[0].catalog_product_id or "-") not in dismissed:
            candidates.append(_snapshot(saved[0]))
    owner_id = db.scalar(select(SchoolList.owner_id).where(SchoolList.id == item.list_id))
    refresh_from_listings(db, owner_id, listings)
    reference = _reference(db, search, item)
    ref_title = reference.title if reference else ""
    ref_catalog = catalog_id(reference.original_url) if reference else ""
    auto_changes = 0
    if candidates and autopilot_on(db):
        auto_changes = apply_autopilot(db, item, candidates, ref_title, ref_catalog, suspicious_term)
    rows = db.execute(select(SchoolListOption, Product).join(Product, Product.id == SchoolListOption.product_id)
                      .where(SchoolListOption.item_id == item.id)).all()
    existing = []
    for o, p in rows:
        if is_unavailable(p):
            continue
        price = effective_price({"price": p.price, "regular_price": p.regular_price})
        qty, _ = buy_plan(o, p, item)
        existing.append({"slot": o.slot, "price": price, "cost": round(price * qty, 2) if price is not None else None,
                         "url": p.original_url, "catalog_id": catalog_id(p.original_url)})
    empty = [slot for slot in (0, 1, 2) if slot not in {e["slot"] for e in existing}]
    result = matching.pick(matching.make_reference(item.name, item.color, ref_title, item.requested), candidates, existing, empty,
                           reference_catalog=ref_catalog, suspicious=suspicious_term)
    result["auto_changes"] = auto_changes
    search.suggestions = json.dumps(result, ensure_ascii=False, default=str)
    search.result_count, search.error, search.finished_at = len(seen), error[:500], moment
    # Achou o que serve se sobrou sugestão ou se o piloto já pôs (ou manteve) uma opção com o anúncio aceito.
    found = any(result["slots"].values()) or result["cheaper"] or auto_changes or result.get("accepted", 0)
    search.status = "failed" if error and not seen else ("done" if found else "no_results")
    db.commit()
    return search


def latest_searches(db: Session, item_ids: list[int]) -> dict[int, SchoolItemSearch]:
    out: dict[int, SchoolItemSearch] = {}
    if item_ids:
        for row in db.scalars(select(SchoolItemSearch).where(SchoolItemSearch.item_id.in_(item_ids))
                              .order_by(SchoolItemSearch.id.desc())):
            out.setdefault(row.item_id, row)
    return out


def search_view(search: SchoolItemSearch | None, item: SchoolListItem, options: list[dict]) -> dict | None:
    """Sugestões ainda válidas: sem as descartadas e sem as que já viraram opção."""
    if search is None:
        return None
    try:
        data = json.loads(search.suggestions or "{}")
    except ValueError:
        data = {}
    dismissed = _dismissed(item)
    in_use = {normalize_product_url(o["original_url"]) for o in options}
    keep = lambda rows: [r for r in rows or [] if r.get("external_id") not in dismissed and r.get("url") not in in_use]
    filled = {o["slot"] for o in options if not o["unavailable"]}
    slots = {k: keep(v) for k, v in (data.get("slots") or {}).items() if int(k) not in filled}
    return {"id": search.id, "status": search.status, "reason": search.reason, "error": search.error,
            "created_at": aware(search.created_at).isoformat() if search.created_at else None,
            "finished_at": aware(search.finished_at).isoformat() if search.finished_at else None,
            "result_count": search.result_count, "accepted": data.get("accepted", 0), "rejected": data.get("rejected", 0),
            "reasons": data.get("reasons", {}), "slots": slots, "cheaper": keep(data.get("cheaper")),
            "auto_changes": data.get("auto_changes", 0)}


def use_suggestion(db: Session, item: SchoolListItem, listing_id: int, slot: int) -> Product:
    """"Usar": o anúncio sugerido vira a opção escolhida (o link de afiliado é gerado em seguida pelo painel)."""
    from app.searches.service import product_for
    listing = db.get(Listing, listing_id)
    if listing is None:
        raise LookupError("Sugestão não encontrada. Busque de novo.")
    product = product_for(db, listing)
    product.availability = ""
    set_option(db, item, slot, product)
    spread_option(db, item, slot)
    db.commit()
    return product


def dismiss_suggestion(db: Session, item: SchoolListItem, external_id: str) -> None:
    dismissed = _dismissed(item)
    dismissed.add(external_id.strip().upper()[:40])
    item.dismissed = json.dumps(sorted(dismissed)[-500:])
    db.commit()


# ---------------------------------------------------------------- piloto automático

def autopilot_on(db: Session) -> bool:
    from app.models.automation import AutomationRule
    value = db.scalar(select(AutomationRule.school_autopilot).order_by(AutomationRule.id).limit(1))
    return value is not False


def _option_cost(option: SchoolListOption, product: Product, item: SchoolListItem) -> float | None:
    price = effective_price({"price": product.price, "regular_price": product.regular_price})
    if price is None or is_unavailable(product):
        return None
    qty, _ = buy_plan(option, product, item)
    return round(price * qty, 2)


def exact_only(item: SchoolListItem) -> bool:
    """Itens do coletivo recebem só opções que são exatamente o pedido."""
    return (item.section or "coletivo") == "coletivo"


def apply_autopilot(db: Session, item: SchoolListItem, candidates: list[dict], ref_title: str = "", ref_catalog: str = "",
                    suspicious=None) -> int:
    """Resultados de uma busca viram as opções automáticas do item e dos iguais (cada um pelo seu pedido).

    Opções fixadas (escolhidas por você) nunca mudam e não se repetem. As vagas livres das opções 1 a 3
    recebem os anúncios de menor custo para cumprir o pedido; uma automática só é trocada por outra ao menos
    3% mais barata. Devolve quantas opções mudaram."""
    from app.searches.service import product_for
    changed = 0
    for target in [item, *linked_twins(db, item)]:
        dismissed = _dismissed(target)
        pool = [c for c in candidates if c.get("external_id") not in dismissed
                and (c.get("catalog_product_id") or "-") not in dismissed]
        rows = db.execute(select(SchoolListOption, Product).join(Product, Product.id == SchoolListOption.product_id)
                          .where(SchoolListOption.item_id == target.id)).all()
        pinned = [(o, p) for o, p in rows if not o.auto]
        autos = [(o, p) for o, p in rows if o.auto]
        free = [slot for slot in range(min(AUTO_SLOTS, max_slots(target.section)))
                if slot not in {o.slot for o, _ in pinned}]
        reference = matching.make_reference(target.name, target.color, ref_title, target.requested)
        # Coletivo: só o que é exatamente o pedido (a escola compara item por item). Individual aceita parecidos.
        strict = exact_only(target)
        accepted, _ = matching.accept(reference, pool, {p.original_url for _, p in pinned},
                                      {catalog_id(p.original_url) for _, p in pinned} - {""}, ref_catalog, suspicious, strict)
        current, inexact = [], []
        for o, p in autos:
            cost = _option_cost(o, p, target)
            if cost is None or o.slot not in free:
                continue
            row = {"url": p.original_url, "catalog_id": catalog_id(p.original_url), "cost": cost, "slot": o.slot}
            # Automática que não é exatamente o pedido (de antes da regra) dá lugar a uma exata, quando a busca acha.
            if strict and p.title and matching.compare(reference, p.title, True)[0]:
                inexact.append(row)
            else:
                current.append(row)
        chosen = matching.auto_choice(accepted, current, len(free))
        # Sem exata suficiente, a antiga fica (o item não fica vazio por causa da regra).
        spare = len(free) - len(chosen)
        chosen += [dict(r, current=True) for r in sorted(inexact, key=lambda r: r["cost"])[:max(0, spare)]]
        keep = {c["slot"] for c in chosen if c.get("current")}
        for o, _ in autos:
            if o.slot not in keep:
                db.delete(o); changed += 1
        db.flush()
        open_slots = [slot for slot in free if slot not in keep]
        for row in [c for c in chosen if not c.get("current")]:
            listing = db.get(Listing, row.get("listing_id")) if row.get("listing_id") else None
            if listing is None or not open_slots:
                continue
            product = product_for(db, listing)
            product.availability = ""
            set_option(db, target, open_slots.pop(0), product, auto=True)
            changed += 1
    db.flush()
    return changed


def refresh_from_listings(db: Session, owner_id: int | None, listings: list[Listing]) -> int:
    """O preço vem da página de busca: produto das listas que apareceu na busca fica conferido agora
    (sem abrir a página do produto)."""
    from app.searches.service import product_for
    by_url = {normalize_product_url(l.url): l for l in listings if l.url and l.price}
    if not by_url or owner_id is None:
        return 0
    rows = db.scalars(select(Product).join(SchoolListOption, SchoolListOption.product_id == Product.id)
                      .join(SchoolListItem, SchoolListItem.id == SchoolListOption.item_id)
                      .join(SchoolList, SchoolList.id == SchoolListItem.list_id)
                      .where(SchoolList.owner_id == owner_id, Product.original_url.in_(list(by_url))).distinct())
    done = 0
    for product in rows:
        product_for(db, by_url[product.original_url])
        product.availability = ""
        for option in db.scalars(select(SchoolListOption).where(SchoolListOption.product_id == product.id)):
            option.last_error, option.refresh_claimed_at = "", None
        done += 1
    db.flush()
    return done


def unique_requests(db: Session, owner_id: int, year_from: int | None = None) -> dict[str, list[SchoolListItem]]:
    """Os pedidos diferentes: itens iguais com "Editar junto" são um pedido só (uma busca vale para todos)."""
    query = select(SchoolListItem).join(SchoolList, SchoolList.id == SchoolListItem.list_id).where(SchoolList.owner_id == owner_id)
    if year_from is not None:
        query = query.where(SchoolList.year >= year_from)
    out: dict[str, list[SchoolListItem]] = {}
    for item in db.scalars(query.order_by(SchoolListItem.id)):
        out.setdefault(item_key(item) if item.linked is not False else f"#{item.id}", []).append(item)
    return out


def autopilot_round_start(db: Session, moment: datetime | None = None) -> datetime:
    """A busca diária começa no primeiro horário de conferência do dia (6h, se não houver horários)."""
    moment = moment or now()
    times = school_refresh_times(db) or [(6, 0)]
    hour, minute = min(times)
    local = moment.astimezone(BRASILIA)
    return local.replace(hour=hour, minute=minute, second=0, microsecond=0).astimezone(timezone.utc)


def queue_auto_searches(db: Session, owner_id: int, force: bool = False) -> int:
    """Uma busca por dia de cada pedido diferente (a partir do primeiro horário de conferência).
    force: busca tudo de novo agora (menos o que já está na fila)."""
    if not autopilot_on(db):
        return 0
    moment = now()
    start = autopilot_round_start(db, moment)
    if moment < start and not force:
        return 0
    groups = unique_requests(db, owner_id, moment.astimezone(BRASILIA).year)
    ids = [i.id for items in groups.values() for i in items]
    if not ids:
        return 0
    active = set(db.scalars(select(SchoolItemSearch.item_id).where(
        SchoolItemSearch.item_id.in_(ids), SchoolItemSearch.status.in_(("queued", "running")))))
    recent = set() if force else set(db.scalars(select(SchoolItemSearch.item_id).where(
        SchoolItemSearch.item_id.in_(ids), SchoolItemSearch.created_at >= start)))
    count = dict(db.execute(select(SchoolListOption.item_id, func.count()).where(SchoolListOption.item_id.in_(ids))
                            .group_by(SchoolListOption.item_id)).all())
    queued = 0
    for items in groups.values():
        item_ids = {i.id for i in items}
        if item_ids & active or item_ids & recent:
            continue
        # O item com mais opções dá a referência (nome do produto) para a busca.
        main = max(items, key=lambda i: (count.get(i.id, 0), -i.id))
        queue_search(db, main, owner_id, reason="auto")
        queued += 1
    if queued:
        db.commit()
    return queued


def veto_option(db: Session, item: SchoolListItem, slot: int, owner_id: int) -> int:
    """"Não usar este": o anúncio (e o mesmo produto de catálogo) sai do item e dos iguais e não volta
    pelo automático. Uma busca nova preenche a vaga."""
    option = _option_at(db, item.id, slot)
    if option is None:
        raise LookupError("Opção não encontrada")
    product = db.get(Product, option.product_id)
    keys = {catalog_id(product.original_url)}
    match = _LISTING.search(product.original_url or "")
    if match and not keys - {""}:
        keys.add(f"MLB{match.group(1)}")
    keys |= set(db.scalars(select(Listing.external_id).where(Listing.url.like(f"{product.original_url}%"))))
    keys = {k.upper()[:40] for k in keys if k}
    removed = 0
    for target in [item, *linked_twins(db, item)]:
        target.dismissed = json.dumps(sorted(_dismissed(target) | keys)[-500:])
        for other in db.scalars(select(SchoolListOption).where(SchoolListOption.item_id == target.id,
                                                               SchoolListOption.product_id == product.id)):
            db.delete(other); removed += 1
    db.flush()
    queue_search(db, item, owner_id, reason="auto")
    db.commit()
    return removed


def main_option(options: list[dict]) -> dict | None:
    """A opção que a página dos pais já traz escolhida: a de menor custo para cumprir o pedido."""
    priced = [o for o in options if option_price(o) is not None]
    return min(priced, key=lambda o: (option_price(o), o["slot"])) if priced else None


def autopilot_overview(db: Session, owner_id: int) -> dict:
    """Painel do piloto automático: o andamento da busca do dia e só o que precisa de você."""
    moment = now()
    start = autopilot_round_start(db, moment)
    if moment < start:
        start -= timedelta(days=1)
    groups = unique_requests(db, owner_id, moment.astimezone(BRASILIA).year)
    ids = [i.id for items in groups.values() for i in items]
    latest = latest_searches(db, ids)
    lists = {l.id: l for l in db.scalars(select(SchoolList).where(SchoolList.owner_id == owner_id))}
    rows = db.execute(select(SchoolListOption, Product).join(Product, Product.id == SchoolListOption.product_id)
                      .where(SchoolListOption.item_id.in_(ids))).all() if ids else []
    options: dict[int, list[tuple]] = {}
    for o, p in rows:
        options.setdefault(o.item_id, []).append((o, p))
    searched = queued = failed = 0
    empty, pinned_out, links = [], [], {}
    for items in groups.values():
        last = max((latest[i.id] for i in items if i.id in latest), key=lambda s: s.id, default=None)
        if last is not None and last.status in ("queued", "running"):
            queued += 1
        elif last is not None and aware(last.created_at) >= start:
            searched += 1
            failed += last.status == "failed"
        where = [{"list_id": i.list_id, "item_id": i.id, "school": lists[i.list_id].school, "grade": lists[i.list_id].grade}
                 for i in items if i.list_id in lists]
        first = items[0]
        reads = {i.id: [option_read(o, p, i) for o, p in options.get(i.id, [])] for i in items}
        if all(main_option(reads[i.id]) is None for i in items):
            empty.append({"name": first.name, "color": first.color, "requested": first.requested, "where": where,
                          "search": last.status if last else None, "error": (last.error if last else "") or "",
                          "rejected": _reasons(last)})
        for i in items:
            for o in reads[i.id]:
                if not o["auto"] and o["unavailable"]:
                    pinned_out.append({"name": i.name, "item_id": i.id, "list_id": i.list_id, "slot": o["slot"], "title": o["title"],
                                       "school": lists[i.list_id].school, "grade": lists[i.list_id].grade})
            main = main_option(reads[i.id])
            if main is not None and (not main["has_affiliate_link"] or main["affiliate_ok"] is False):
                entry = links.setdefault(main["product_id"], {"product_id": main["product_id"], "title": main["title"],
                                                              "original_url": main["original_url"],
                                                              "affiliate_url": main["affiliate_url"], "items": 0})
                entry["items"] += 1
    # A extensão pegou alguma busca há pouco? Com buscas na fila e nada pego há 10 min, a busca está parada.
    last_pickup = aware(db.scalar(select(func.max(SchoolItemSearch.started_at)).where(SchoolItemSearch.owner_id == owner_id)))
    stalled = queued > 0 and (last_pickup is None or last_pickup < moment - timedelta(minutes=STALL_MINUTES))
    return {"enabled": autopilot_on(db), "round_start": start.isoformat(), "requests": len(groups),
            "recent": recent_searches(db, owner_id),
            "last_pickup_at": last_pickup.isoformat() if last_pickup else None, "stalled": stalled,
            "items": len(ids), "searched_today": searched, "queued": queued, "failed_today": failed,
            "auto_options": sum(1 for o, _ in rows if o.auto), "pinned_options": sum(1 for o, _ in rows if not o.auto),
            "empty": empty, "pinned_unavailable": pinned_out,
            "missing_links": sorted(links.values(), key=lambda e: -e["items"])}


def recent_searches(db: Session, owner_id: int, limit: int = 8) -> list[dict]:
    """As últimas buscas terminadas: o que a extensão leu, o que passou na conferência e o que mudou na lista."""
    out = []
    rows = db.execute(select(SchoolItemSearch, SchoolListItem).join(SchoolListItem, SchoolListItem.id == SchoolItemSearch.item_id)
                      .where(SchoolItemSearch.owner_id == owner_id, SchoolItemSearch.finished_at.is_not(None))
                      .order_by(SchoolItemSearch.finished_at.desc(), SchoolItemSearch.id.desc()).limit(limit)).all()
    for search, item in rows:
        try:
            data = json.loads(search.suggestions or "{}")
        except ValueError:
            data = {}
        try:
            terms = [t.get("term", "") for t in json.loads(search.terms or "[]")]
        except ValueError:
            terms = []
        out.append({"id": search.id, "item_id": item.id, "list_id": item.list_id, "name": item.name, "color": item.color,
                    "status": search.status, "reason": search.reason, "finished_at": aware(search.finished_at).isoformat(),
                    "term": terms[0] if terms else "", "read": search.result_count or 0, "accepted": data.get("accepted", 0),
                    "changed": data.get("auto_changes", 0), "error": search.error or "", "rejected": data.get("reasons", {})})
    return out


def _reasons(search: SchoolItemSearch | None) -> dict:
    if search is None or not search.suggestions:
        return {}
    try:
        return json.loads(search.suggestions).get("reasons", {})
    except ValueError:
        return {}


def release_options(db: Session, owner_id: int, list_id: int | None = None) -> int:
    """Passa as opções fixadas para o automático (a próxima busca pode trocá-las por mais baratas)."""
    query = (select(SchoolListOption).join(SchoolListItem, SchoolListItem.id == SchoolListOption.item_id)
             .join(SchoolList, SchoolList.id == SchoolListItem.list_id)
             .where(SchoolList.owner_id == owner_id, SchoolListOption.auto.is_(False), SchoolListOption.slot < AUTO_SLOTS))
    if list_id is not None:
        query = query.where(SchoolList.id == list_id)
    rows = list(db.scalars(query))
    for option in rows:
        option.auto = True
    db.commit()
    return len(rows)


# ---------------------------------------------------------------- página dos pais

def page_data(detail: dict) -> dict:
    """Só o que a página pública precisa (sem ids internos nem endereços locais)."""
    items = []
    for item in detail["items"]:
        options = [{"label": o["label"], "title": o["title"], "price": effective_price(o),
                    "original_price": o["original_price"] if (o["original_price"] or 0) > (effective_price(o) or 0) else None,
                    "pay_price": o["price"] if condition_label(o) else None, "pay_note": condition_label(o),
                    # "mp": só com saldo no Mercado Pago (a página pergunta); "pix": vale para todos que pagam no Pix.
                    "pay_kind": payment_kind(condition_label(o)) if condition_label(o) else "",
                    # Cupom do anúncio: aparece na opção, mas não entra no total (cada pessoa precisa ativar no ML).
                    "coupon": o.get("coupon") or "",
                    "qty": o["buy_qty"], "qty_note": page_qty_note(o), "image": o["image_source_url"], "url": buy_link_from(o),
                    "key": ml_id(o["original_url"]), "_cost": option_price(o)}
                   for o in item["options"] if effective_price(o) is not None and not o.get("unavailable")]
        # Já vem escolhida a de menor custo para cumprir o pedido (o total começa completo).
        cheapest = min(range(len(options)), key=lambda j: options[j]["_cost"]) if options else 0
        for o in options:
            o.pop("_cost")
        # Item sem opção com preço também aparece (fora do total), para a lista não ficar incompleta.
        items.append({"section": item["section"], "name": item["name"], "requested": item["requested"],
                      "color": item["color"], "options": options,
                      "default": cheapest})
    return {"school": detail["school"], "grade": detail["grade"], "year": detail["year"], "items": items}


def page_qty_note(option: dict) -> str:
    """Para os pais: o que vem no anúncio e o que sobra ("c/ 12 un. · sobram 8 un."), quando não é só uma unidade."""
    note = option.get("qty_note") or ""
    if not option.get("qty_auto") or option.get("auto_qty") != option.get("buy_qty"):
        return ""
    parts = [p for p in note.split(" · ") if p.startswith("anúncio: ") or p.startswith("sobram ")]
    if option.get("buy_qty") == 1 and not any(p.startswith("sobram ") for p in parts):
        return ""                       # a embalagem é exatamente o pedido: nada a explicar
    return " · ".join(p.replace("anúncio: ", "vem ") for p in parts)


def buy_link_from(option: dict) -> str:
    ok = option["has_affiliate_link"] and option.get("affiliate_ok") is not False
    return option["affiliate_url"] if ok else option["original_url"]


DEFAULT_MP_HELP_MESSAGE = ("Olá! Vi a lista de material da {escola} ({serie}) e quero ajuda para criar "
                           "minha conta no Mercado Pago.")


def whatsapp_number(text: str) -> str:
    """Só os dígitos, com 55 na frente quando vier só DDD + número. Vazio se não parecer um celular do Brasil."""
    digits = re.sub(r"\D", "", text or "")
    if len(digits) in (10, 11):
        digits = "55" + digits
    return digits if len(digits) in (12, 13) and digits.startswith("55") else ""


def whatsapp_link(number: str, message: str, school: str = "", grade: str = "") -> str:
    """Link wa.me que abre o WhatsApp de quem clicou com a mensagem pronta para o seu número."""
    phone = whatsapp_number(number)
    if not phone:
        return ""
    text = (message or DEFAULT_MP_HELP_MESSAGE).replace("{escola}", school or "escola").replace("{serie}", grade or "série")
    from urllib.parse import quote
    return f"https://wa.me/{phone}?text={quote(text.strip()[:600])}"


def render_page(detail: dict, disclosure: str = "#publi", checked_at: datetime | None = None,
                greeting: str = "", switch_url: str = "", help_url: str = "") -> str:
    """Página única (HTML + CSS + JS, sem dependências) para publicar no seu site ou landing."""
    data = page_data(detail)
    # Convite para quem não tem conta no Mercado Pago (só com WhatsApp configurado no painel).
    data["help_url"] = help_url if help_url.startswith("https://wa.me/") else ""
    stamp = (checked_at or now()).astimezone(timezone(timedelta(hours=-3))).strftime("%d/%m/%Y às %H:%M")
    # JSON dentro de <script>: "</" quebrado para não fechar a tag antes da hora.
    payload = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    title = html.escape(f"Material escolar {data['year']} – {data['grade']}".strip(" –"))
    school = html.escape(data["school"])
    return (PAGE_TEMPLATE.replace("{{TITLE}}", title).replace("{{SCHOOL}}", school)
            .replace("{{DISCLOSURE}}", html.escape(disclosure or "#publi")).replace("{{STAMP}}", html.escape(stamp))
            .replace("{{GREETING}}", _greeting(greeting, switch_url)).replace("{{DATA}}", payload))


def _greeting(greeting: str, switch_url: str) -> str:
    if not greeting:
        return ""
    link = f' · <a href="{html.escape(switch_url)}">trocar aluno</a>' if switch_url else ""
    return f'<p class="hello">{html.escape(greeting)}{link}</p>'


def render_landing(school: str, options: list[tuple[str, str]], action: str, contact: str = "", error: str = "",
                   student: str = "", disclosure: str = "#publi") -> str:
    """Entrada da escola: o responsável informa o nome do aluno e a turma e vai direto para a lista da série."""
    opts = "".join(f'<option value="{html.escape(v)}">{html.escape(label)}</option>' for v, label in options)
    contact_line = (f" Para pedir a exclusão dos dados, fale com {html.escape(contact)}." if contact
                    else " Você pode pedir a exclusão dos dados a qualquer momento a quem enviou este link.")
    return (LANDING_TEMPLATE.replace("{{SCHOOL}}", html.escape(school or "Material escolar"))
            .replace("{{ACTION}}", html.escape(action)).replace("{{OPTIONS}}", opts)
            .replace("{{ERROR}}", f'<p class="err" role="alert">{html.escape(error)}</p>' if error else "")
            .replace("{{STUDENT}}", html.escape(student)).replace("{{CONTACT}}", contact_line)
            .replace("{{DISCLOSURE}}", html.escape(disclosure or "#publi")))

LANDING_TEMPLATE = """<!doctype html>
<html lang="pt-BR">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="robots" content="noindex">
<title>Material escolar · {{SCHOOL}}</title>
<style>
:root{--bg:#FBF8F1;--ink:#1C2340;--muted:#5F6478;--line:#ECE6D8;--line2:#D9D2C2;--navy:#C62828;--navy2:#A31F1F;--sun:#FFC83D}
*{box-sizing:border-box}html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 Inter,system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
.band{background:var(--navy);height:150px}
main{max-width:460px;margin:-118px auto 0;padding:0 16px 40px}
.top{display:flex;justify-content:flex-end;margin-bottom:14px}
.publi{font-size:12px;font-weight:700;color:#fff;border:1px solid rgba(255,255,255,.35);background:rgba(255,255,255,.08);border-radius:6px;padding:3px 8px}
.card{position:relative;background:#fff;border:1px solid var(--line);border-radius:20px;padding:22px 20px 22px 34px;display:flex;flex-direction:column;gap:16px;
  box-shadow:0 1px 2px rgba(28,35,64,.06),0 14px 34px rgba(28,35,64,.10)}
.card::before{content:"";position:absolute;left:20px;top:0;bottom:0;width:2px;background:#F2B1A6}
h1{display:inline;font-size:26px;line-height:1.3;margin:0;letter-spacing:-.015em;
  background:linear-gradient(transparent 58%,var(--sun) 58%,var(--sun) 90%,transparent 90%);-webkit-box-decoration-break:clone;box-decoration-break:clone}
.intro{margin:0;color:var(--muted)}
label{display:flex;flex-direction:column;gap:6px;font-size:14px;font-weight:700}
input[type=text],select{font:inherit;font-size:16px;min-height:50px;padding:10px 12px;border:1px solid var(--line2);border-radius:12px;background:#fff;color:var(--ink);width:100%}
input[type=text]:focus,select:focus{outline:3px solid var(--sun);outline-offset:1px;border-color:var(--navy)}
.consent{flex-direction:row;align-items:flex-start;gap:10px;font-weight:400;font-size:13px;color:var(--muted);line-height:1.45}
.consent input{width:22px;height:22px;margin:0;accent-color:var(--navy);flex:none}
button{font:inherit;font-size:16px;font-weight:800;min-height:52px;border-radius:12px;border:0;background:var(--navy);color:#fff;cursor:pointer;box-shadow:0 4px 12px rgba(198,40,40,.25)}
button:hover{background:var(--navy2)}button:focus-visible{outline:3px solid var(--sun);outline-offset:2px}
.err{color:#B3261E;background:#FCEEEE;border-radius:10px;padding:10px 12px;margin:0;font-size:14px}
@media (min-width:700px){.band{height:190px}main{margin-top:-150px}h1{font-size:32px}.card{padding:30px 30px 30px 50px}.card::before{left:30px}}
</style></head>
<body><div class="band"></div><main>
<div class="top"><span class="publi">{{DISCLOSURE}}</span></div>
<form class="card" method="post" action="{{ACTION}}">
<div><h1>{{SCHOOL}}</h1></div>
<p class="intro">Informe o nome do aluno e a turma para ver a lista de material da série, com os preços de hoje.</p>
{{ERROR}}
<label>Nome do aluno<input type="text" name="student_name" required maxlength="120" autocomplete="off" value="{{STUDENT}}"></label>
<label>Turma<select name="turma" required><option value="">Escolha a turma</option>{{OPTIONS}}</select></label>
<label class="consent"><input type="checkbox" name="consent" value="1" required>
<span>Sou responsável por este aluno e autorizo guardar o nome e a turma informados para montar a lista e controlar os acessos desta página. Nada mais é coletado.{{CONTACT}}</span></label>
<button type="submit">Ver a lista</button>
</form>
</main></body></html>
"""


PAGE_TEMPLATE = """<!doctype html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>{{TITLE}}</title>
<style>
:root{--bg:#FBF8F1;--ink:#1C2340;--muted:#5F6478;--line:#ECE6D8;--line2:#D9D2C2;--navy:#C62828;--navy2:#A31F1F;--sky:#FDEEEE;--sun:#FFC83D;--sun2:#FFF3CC;--coral:#D9472F;--coral2:#FDE7E2;--mint:#1E8A5A;--mint2:#E3F4EA;--on:#FBD5D5;--shadow:0 1px 2px rgba(28,35,64,.06),0 6px 18px rgba(28,35,64,.05)}
*{box-sizing:border-box}html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.45 Inter,system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;padding-bottom:92px}
a{color:var(--navy)}button{font:inherit;color:inherit}
header{background:var(--navy);color:#fff}
.wrap{max-width:1120px;margin:0 auto;padding:0 16px}
.top{display:flex;align-items:center;justify-content:space-between;gap:12px;min-height:54px}
.school{font-weight:800;font-size:15px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;display:flex;align-items:center;gap:8px}
.school::before{content:"";flex:none;width:10px;height:10px;border-radius:3px;background:var(--sun)}
.publi{flex:none;font-size:12px;font-weight:700;color:#fff;border:1px solid rgba(255,255,255,.35);background:rgba(255,255,255,.08);border-radius:6px;padding:3px 8px}
.hero{position:relative;margin-top:16px;padding:18px 18px 20px 34px;background-color:#fff;border:1px solid var(--line);border-radius:18px;box-shadow:var(--shadow);
  background-image:repeating-linear-gradient(to bottom,transparent 0,transparent 27px,#E7ECF7 27px,#E7ECF7 28px)}
.hero::before{content:"";position:absolute;left:20px;top:0;bottom:0;width:2px;background:#F2B1A6}
.hello{font-size:13px;color:var(--muted);margin:0 0 8px}.hello a{font-weight:600}
h1{display:inline;font-size:25px;line-height:1.3;margin:0;letter-spacing:-.015em;color:var(--ink);
  background:linear-gradient(transparent 58%,var(--sun) 58%,var(--sun) 90%,transparent 90%);-webkit-box-decoration-break:clone;box-decoration-break:clone}
.lead{margin:10px 0 0;color:var(--muted);max-width:620px}
.tabs{display:grid;grid-template-columns:1fr 1fr;gap:8px;position:sticky;top:0;z-index:5;background:var(--bg);padding:12px 0}
.tabs:empty{display:none}
.tab{text-align:left;padding:11px 12px;border-radius:12px;border:1px solid var(--line2);background:#fff;cursor:pointer;display:flex;justify-content:space-between;align-items:baseline;gap:6px;min-width:0}
.tab span{font-weight:800;font-size:15px}.tab small{font-size:13px;color:var(--muted);white-space:nowrap;font-weight:600}.tab em{display:none;font-style:normal;font-weight:400}
.tab[aria-selected=true]{background:var(--navy);border-color:var(--navy);color:#fff;box-shadow:0 4px 12px rgba(198,40,40,.25)}.tab[aria-selected=true] small{color:var(--sun)}
.layout{display:grid;gap:16px;padding:4px 0 24px}
.list{display:flex;flex-direction:column;gap:12px;min-width:0}
.card{background:#fff;border:1px solid var(--line);border-radius:18px;padding:14px;display:grid;gap:12px;align-items:start;box-shadow:var(--shadow);
  grid-template-columns:72px minmax(0,1fr);grid-template-areas:"img info" "opts opts" "foot foot" "acts acts"}
.card.done{border-color:#A9D9C0;box-shadow:inset 4px 0 0 var(--mint),var(--shadow)}
.img{grid-area:img;width:72px;height:72px;border-radius:12px;border:1px solid var(--line);background:#fff;object-fit:contain}
.ph{display:flex;align-items:center;justify-content:center;color:#D98C8C;background:var(--sky);border-color:#F6D3D3}
.info{grid-area:info;min-width:0}
.name{font-size:16px;font-weight:800;margin:0;line-height:1.3}
.meta{margin:3px 0 0;font-size:13px;color:var(--muted)}
.prod{margin:4px 0 0;font-size:13px;color:#3C4260;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.opts{grid-area:opts;min-width:0;margin:0 -14px}
.ohint{margin:0 14px 6px;font-size:12.5px;color:var(--muted);display:flex;justify-content:space-between;gap:8px}.ohint b{color:var(--ink);font-weight:700}
.orow{display:flex;gap:10px;overflow-x:auto;scroll-snap-type:x mandatory;scroll-padding:0 14px;padding:2px 14px 6px;scrollbar-width:thin}
.oc{flex:0 0 142px;scroll-snap-align:start;position:relative;display:flex;flex-direction:column;gap:3px;padding:8px;border-radius:14px;border:1px solid var(--line2);background:#fff;cursor:pointer;text-align:left;font:inherit;color:inherit}
.oc .oi{width:100%;height:86px;border-radius:10px;object-fit:contain;background:#fff}
.oc .oi.ph{display:flex;align-items:center;justify-content:center}
.oc .ol{font-size:12px;font-weight:800;color:var(--muted);text-transform:uppercase;letter-spacing:.02em}
.oc .ot{font-size:12px;line-height:1.3;color:#3C4260;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;min-height:31px}
.oc b{font-size:15.5px}
.oc[aria-pressed=true]{border-color:var(--navy);background:var(--sun2);box-shadow:inset 0 0 0 1px var(--navy)}.oc[aria-pressed=true] .ol{color:var(--navy)}
.oc[aria-pressed=true]::after{content:"✓";position:absolute;top:6px;right:6px;width:22px;height:22px;border-radius:50%;background:var(--navy);color:#fff;font-size:13px;font-weight:800;display:flex;align-items:center;justify-content:center}
.foot{grid-area:foot;display:flex;align-items:center;justify-content:space-between;gap:12px}
.qty{display:flex;align-items:center;border:1px solid var(--line2);border-radius:12px;background:#fff}
.qty button{width:44px;height:44px;border:0;background:none;font-size:20px;cursor:pointer;color:var(--navy);font-weight:700}
.qty span{min-width:24px;text-align:center;font-weight:800}
.price{display:flex;flex-direction:column;align-items:flex-end;text-align:right;gap:2px}
.price b{font-size:21px;line-height:1.15;letter-spacing:-.01em}.was{font-size:12px;color:var(--muted)}.was s{margin-left:6px}
.ask{background:var(--sun2);border:1px solid #F3DC8B;border-radius:18px;padding:14px;display:flex;flex-direction:column;gap:10px}
.ask p{margin:0;font-size:14px}.ask .seg{display:grid;grid-template-columns:1fr 1fr;gap:8px}
.ask .seg button{min-height:44px;border-radius:12px;border:1px solid var(--line2);background:#fff;font-weight:700;cursor:pointer}
.ask .seg button[aria-pressed=true]{background:var(--navy);border-color:var(--navy);color:#fff}
.alt{font-size:12px;color:var(--muted)}.pay2{font-size:12px;font-weight:700;color:var(--ink);background:#EFEDE6;border-radius:6px;padding:1px 6px}
.gate{background:#fff;border:2px solid #F3DC8B;border-radius:22px;padding:18px;margin:14px 0;display:flex;flex-direction:column;gap:14px;box-shadow:var(--shadow)}
.gate h2{margin:0;font-size:22px;line-height:1.2}.gate p{margin:0}.gate .step{align-self:flex-start;background:var(--sun2);color:#7A5A00;font-weight:800;font-size:12px;letter-spacing:.04em;text-transform:uppercase;border-radius:999px;padding:4px 10px}
.ex{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:10px}
.exc{display:grid;grid-template-columns:84px 1fr;gap:10px;align-items:center;border:1px solid var(--line);border-radius:16px;padding:10px;background:var(--bg)}
.exc img,.exc .ph{width:84px;height:84px;object-fit:contain;background:#fff;border-radius:12px;border:1px solid var(--line);display:grid;place-items:center;color:var(--muted)}
.exc .t{font-size:13px;font-weight:600;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;margin-bottom:4px}
.exc .r{display:flex;justify-content:space-between;gap:8px;font-size:13px}.exc .r.y b{color:var(--mint)}.exc .r.n{color:var(--muted)}
.exc .save{display:inline-block;margin-top:4px;font-size:12px;font-weight:800;color:var(--mint);background:var(--mint2);border-radius:6px;padding:1px 6px}
.mock{border:1px dashed var(--line2);border-radius:14px;padding:12px;background:#fff;font-size:14px}.mock .big{font-size:22px;font-weight:800}.mock .g{color:var(--mint);font-weight:700}.mock small{color:var(--muted)}
.faq{display:grid;gap:8px}.faq details{border:1px solid var(--line);border-radius:12px;padding:10px 12px;background:#fff}.faq summary{font-weight:700;cursor:pointer}.faq p{margin-top:6px;font-size:14px;color:var(--ink)}
.choose{display:grid;grid-template-columns:1fr 1fr;gap:10px}.choose button{min-height:56px;border-radius:14px;font-size:16px;font-weight:800;cursor:pointer;border:2px solid var(--navy);background:#fff;color:var(--navy)}
.choose button.yes{background:var(--navy);color:#fff}.gate .note{font-size:12.5px;color:var(--muted)}
.mpbar{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:8px;background:var(--sun2);border:1px solid #F3DC8B;border-radius:16px;padding:10px 14px;margin:14px 0;font-size:14px}
.mpbar button{background:none;border:0;color:var(--navy);font-weight:700;text-decoration:underline;cursor:pointer;min-height:40px}
.gated{display:none!important}
.invite{border-top:1px dashed #E8C766;padding-top:10px;display:flex;flex-direction:column;gap:8px}.invite p{margin:0;font-size:14px}
.wa{display:flex;align-items:center;justify-content:center;min-height:44px;border-radius:12px;background:#1E8A5A;color:#fff;font-weight:800;text-decoration:none}
.cup{margin:4px 0 0;font-size:12.5px;font-weight:700;color:#1E6B45;background:#E8F5EC;border-radius:8px;padding:4px 8px;display:inline-block}
.each{font-size:12px;color:var(--muted)}.pay{font-size:12px;font-weight:700;color:var(--mint);background:var(--mint2);border-radius:6px;padding:1px 6px}.pct{background:var(--coral2);color:var(--coral);border-radius:6px;padding:1px 6px;font-weight:800}
.acts{grid-area:acts;display:grid;grid-template-columns:1fr auto;gap:8px;align-items:center}
.buy{grid-column:1/-1;display:flex;align-items:center;justify-content:center;gap:8px;min-height:48px;border-radius:12px;background:var(--navy);color:#fff;font-weight:800;text-decoration:none;box-shadow:0 3px 10px rgba(198,40,40,.22)}
.buy::after{content:"→";font-weight:700}.buy:hover{background:var(--navy2)}
.tog{font-weight:700;font-size:14px;min-height:42px;border-radius:12px;border:1px solid var(--line2);background:#fff;cursor:pointer;padding:0 14px}
.tog[aria-pressed=true]{background:var(--mint2);border-color:var(--mint);color:var(--mint)}
.link{font-size:14px;font-weight:600;background:none;border:0;color:var(--muted);text-decoration:underline;cursor:pointer;padding:0 6px;min-height:42px}
.card.off{grid-template-areas:"img info" "undo undo";background:#FDFBF6;box-shadow:none}.card.off .img,.card.off .info{opacity:.5}
.undo{grid-area:undo;display:flex;align-items:center;justify-content:space-between;gap:8px;font-size:13px;color:var(--muted);border-top:1px dashed var(--line2);padding-top:4px}
.card.nop{grid-template-areas:"img info"}
.pick{font:inherit;font-weight:800;border:0;cursor:pointer;grid-column:1/-1;min-height:46px;border-radius:12px;background:var(--navy);color:#fff;box-shadow:0 3px 10px rgba(198,40,40,.22)}
.pick.alt{background:#fff;color:var(--navy);border:1px solid var(--navy);box-shadow:none}
.from{margin:5px 0 0;font-size:13.5px;color:var(--ink)}.from b{font-size:15px}
.card.picking{grid-template-areas:"img info" "opts opts" "acts acts"}
.card.picking .img{opacity:.9}
.more{grid-column:1/-1;display:flex;justify-content:space-between;gap:8px}
.nopx{background:#fff;border:1px dashed var(--line2);border-radius:18px;padding:12px 16px}
.nopx summary{cursor:pointer;font-weight:800;font-size:15px}.nopx ul{margin:10px 0 0;padding-left:18px;color:var(--muted);font-size:14px;line-height:1.6}
.nopx p{margin:8px 0 0;font-size:12.5px;color:var(--muted)}
.empty{background:#fff;border:1px dashed var(--line2);border-radius:18px;padding:28px 20px;text-align:center;display:flex;flex-direction:column;gap:4px}
.sum{background:var(--navy);color:#fff;border-radius:18px;padding:20px;display:flex;flex-direction:column;gap:14px;box-shadow:0 10px 28px rgba(198,40,40,.25)}
.label{font-size:13px;color:var(--muted)}.sum .label{color:var(--on)}
.total{font-size:36px;font-weight:800;line-height:1.05;letter-spacing:-.02em}
.row{display:flex;justify-content:space-between;align-items:baseline;gap:8px;font-size:14px}
.bar{height:8px;background:rgba(255,255,255,.18);border-radius:999px;overflow:hidden;margin-top:6px}.bar i{display:block;height:100%;width:0;background:var(--sun);border-radius:999px;transition:width .25s}
.split{display:flex;flex-direction:column;gap:6px;border-top:1px solid rgba(255,255,255,.18);padding-top:12px}.split:empty{display:none}.split .all{font-weight:800;color:var(--sun)}
.btn2{font-size:14px;font-weight:700;min-height:44px;border-radius:12px;border:1px solid rgba(255,255,255,.4);background:transparent;color:#fff;cursor:pointer}.btn2:hover{background:rgba(255,255,255,.08)}
.small{font-size:12px;line-height:1.5;color:var(--on);margin:0}
.mbar{transition:transform .2s}.mbar.hide{transform:translateY(110%)}
.mbar{position:fixed;left:0;right:0;bottom:0;z-index:10;background:var(--navy);color:#fff;box-shadow:0 -6px 20px rgba(28,35,64,.18);padding:10px 16px calc(12px + env(safe-area-inset-bottom));border-radius:18px 18px 0 0}
.mbar .in{max-width:1120px;margin:0 auto;display:flex;align-items:center;justify-content:space-between;gap:16px}
.mbar small{display:block;font-size:12px;color:var(--on)}.mbar b{font-size:23px;letter-spacing:-.01em}
.mbar .cart{text-align:right;font-size:13px;width:132px;color:var(--on)}
button:focus-visible,a:focus-visible{outline:3px solid var(--sun);outline-offset:2px}
@media (min-width:900px){
  body{padding-bottom:0}.mbar{display:none}
  .hero{margin-top:28px;padding:26px 28px 28px 52px}.hero::before{left:32px}h1{font-size:34px}
  .tabs{position:static;display:flex;padding:20px 0 12px}.tab{min-width:230px;flex-direction:column;align-items:flex-start;gap:1px}.tab em{display:inline}.tab small{font-size:12px}
  .layout{grid-template-columns:minmax(0,1fr) 320px;align-items:start}aside{position:sticky;top:16px}
  .card{grid-template-columns:96px minmax(0,1fr) 250px;grid-template-areas:"img info foot" "img opts acts";padding:16px 18px;gap:12px 20px}
  .img{width:96px;height:96px}.opts{margin:0}.ohint{margin:0 0 6px}.orow{padding:2px 0 8px;scroll-padding:0}
  .card.off{grid-template-areas:"img info undo"}.undo{border:0;padding:0;flex-direction:column;align-items:flex-end}
  .card.nop{grid-template-areas:"img info info"}
  .card.picking{grid-template-columns:96px minmax(0,1fr) 250px;grid-template-areas:"img info acts" "opts opts opts"}
}
@media print{
  body{padding:0;background:#fff}header,.tabs,.buy,.tog,.link,.qty button,.btn2,.mbar,.gate,.mpbar button,.opts{display:none}
  .hero,.card{box-shadow:none}.layout{grid-template-columns:1fr}.card{break-inside:avoid}aside{position:static}
  .sum{background:#fff;color:var(--ink);border:1px solid var(--line);box-shadow:none}.sum .label,.small{color:var(--muted)}.split .all{color:var(--ink)}
}
</style>
</head>
<body>
<header><div class="wrap top"><span class="school">{{SCHOOL}}</span><span class="publi">{{DISCLOSURE}}</span></div></header>
<main class="wrap">
<div class="hero">{{GREETING}}<h1>{{TITLE}}</h1>
<p class="lead">Cada item já vem com a opção mais barata que atende o pedido da escola, e o total já soma a lista inteira. Troque a opção se preferir, marque o que já tem em casa e compre no Mercado Livre.</p></div>
<section id="mpGate" aria-live="polite"></section>
<nav class="tabs" role="tablist" id="tabs"></nav>
<div class="layout"><section class="list" id="list" aria-live="polite"></section>
<aside><div class="sum" id="sum">
<div><div class="label" id="sumTitle"></div><div class="total" id="total"></div><div class="label" id="count" style="margin-top:6px"></div></div>
<div><div class="row"><span class="label">No carrinho</span><b id="cartLabel"></b></div><div class="bar"><i id="cartBar"></i></div></div>
<div class="split" id="split"></div>
<button class="btn2" onclick="window.print()">Imprimir ou salvar em PDF</button>
<p class="small">Preços conferidos em {{STAMP}}. O total usa o preço no Pix quando há promoção no Pix, e o preço do Mercado Pago só se você disse que tem conta. O preço e o estoque finais são os do Mercado Livre na hora da compra. O Mercado Livre não deixa colocar vários produtos no carrinho de uma vez: abra cada item e marque "Pus no carrinho".</p>
<p class="small" id="cupNote" hidden>🎟️ Itens com cupom no Mercado Livre: ative o cupom na página do produto antes de comprar. O total aqui não desconta o cupom.</p>
</div></aside></div>
</main>
<div class="mbar"><div class="in"><div><small id="mbLabel"></small><b id="mbTotal"></b></div>
<div class="cart"><span id="mbCart"></span><div class="bar"><i id="mbBar"></i></div></div></div></div>
<script>
const D = {{DATA}};
// v3: cada item já vem com a opção de menor custo; o que a pessoa troca fica salvo (pelo código do produto no ML).
const KEY = 'orcamento3:' + D.school + ':' + D.grade + ':' + D.year;
const brl = v => v.toLocaleString('pt-BR', {style: 'currency', currency: 'BRL'});
const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
let S = {};
try { S = JSON.parse(localStorage.getItem(KEY) || '{}'); } catch (e) { S = {}; }
const save = () => { try { localStorage.setItem(KEY, JSON.stringify(S)); } catch (e) {} };
// Conta no Mercado Pago: algumas promoções valem só para quem paga pelo Mercado Pago. A resposta fica neste navegador.
let MP = '';
try { MP = localStorage.getItem('orcamento:mercado-pago') || ''; } catch (e) { MP = ''; }
const hasMpPromo = D.items.some(it => it.options.some(o => o.pay_kind === 'mp'));
const hasCoupon = D.items.some(it => it.options.some(o => o.coupon));
// Preço que esta pessoa paga: Pix vale para todos; a promoção do Mercado Pago só se ela disse que tem conta.
const unit = o => (o.pay_kind === 'pix' || (o.pay_kind === 'mp' && MP === 'yes')) && o.pay_price ? o.pay_price : o.price;
function payLine(o, qty) {
  if (!o.pay_price) return '';
  if (o.pay_kind === 'pix') return `<span class="pay">no Pix</span><span class="alt">Cartão: ${brl(o.price * qty)}</span>`;
  if (o.pay_kind === 'mp' && MP === 'yes') return `<span class="pay">com conta no Mercado Pago</span><span class="alt">Pix ou cartão: ${brl(o.price * qty)}</span>`;
  if (o.pay_kind === 'mp') return `<span class="pay2">Pix ou cartão</span><span class="alt">Com conta no Mercado Pago: ${brl(o.pay_price * qty)}</span>`;
  return `<span class="alt">${brl(o.pay_price * qty)} ${esc(o.pay_note)}</span>`;
}
// Pergunta do Mercado Pago logo na entrada: a resposta muda os preços e o total da lista inteira.
const mpOptions = D.items.flatMap((it, i) => it.options.map(o => ({it, i, o, save: o.pay_kind === 'mp' && o.pay_price ? (o.price - o.pay_price) * (o.qty || 1) : 0})))
  .filter(x => x.save > 0.009);
const mpItems = new Set(mpOptions.map(x => x.i)).size;
const mpSaveMax = [...new Set(mpOptions.map(x => x.i))].reduce((a, i) => a + Math.max(...mpOptions.filter(x => x.i === i).map(x => x.save)), 0);
const mpExamples = (() => {
  const seen = new Set(), out = [];
  for (const x of [...mpOptions].sort((a, b) => (b.o.image ? 1 : 0) - (a.o.image ? 1 : 0) || b.save - a.save)) {
    if (seen.has(x.i)) continue; seen.add(x.i); out.push(x); if (out.length === 2) break;
  }
  return out;
})();
function exampleCard(x) {
  const q = x.o.qty || 1;
  const img = x.o.image ? `<img src="${esc(x.o.image)}" alt="Foto de ${esc(x.o.title)}" referrerpolicy="no-referrer" loading="lazy">` : `<span class="ph">${PH}</span>`;
  return `<div class="exc">${img}<div><div class="t">${esc(x.it.name)}${q > 1 ? ' (' + q + ' un.)' : ''}</div>
    <div class="r y"><span>Com conta no Mercado Pago</span><b>${brl(x.o.pay_price * q)}</b></div>
    <div class="r n"><span>Sem conta (Pix ou cartão)</span><span>${brl(x.o.price * q)}</span></div>
    <span class="save">Economia de ${brl(x.save)}</span></div></div>`;
}
function mpGate() {
  const box = document.getElementById('mpGate');
  // A pergunta vale para toda lista com preço: as promoções do Mercado Pago entram e saem várias vezes ao dia.
  const askAny = D.items.some(it => it.options.length);
  const ask = askAny && !MP;
  // Até responder, a lista e o total ficam escondidos: assim ninguém vê um preço que não vale para si.
  ['#tabs', '.layout', '.mbar'].forEach(sel => document.querySelector(sel).classList.toggle('gated', ask));
  if (!askAny) { box.innerHTML = ''; return; }
  if (!ask) {
    const invite = MP === 'no' && D.help_url ? `<div class="invite" style="flex-basis:100%"><p><b>Quer criar sua conta no Mercado Pago?</b> É grátis, e com ela você paga menos nos itens marcados. A gente te ajuda pelo WhatsApp.</p>
      <a class="wa" href="${esc(D.help_url)}" target="_blank" rel="noopener">Quero ajuda pelo WhatsApp</a></div>` : '';
    box.innerHTML = `<div class="mpbar"><span>${MP === 'yes'
      ? (mpItems ? '💳 <b>Você tem conta no Mercado Pago:</b> os preços já estão com o desconto de quem paga com o saldo da conta.'
        : '💳 <b>Você tem conta no Mercado Pago:</b> quando algum item entrar em promoção do Mercado Pago, o preço com desconto aparece aqui.')
      : '💳 <b>Você não tem conta no Mercado Pago:</b> os preços são os do Pix ou do cartão.'}</span><button data-mp="">Trocar resposta</button>${invite}</div>`;
    return;
  }
  box.innerHTML = `<div class="gate"><span class="step">Antes de ver a lista</span>
    <h2>Você tem conta no Mercado Pago?</h2>
    <p>${mpItems
      ? `O Mercado Livre dá um <b>desconto extra</b> em ${mpItems === 1 ? 'um item' : mpItems + ' itens'} desta lista para quem paga com o <b>saldo da conta Mercado Pago</b>.
         ${mpSaveMax > 0.009 ? `Com conta, esta lista pode ficar até <b>${brl(mpSaveMax)} mais barata</b>.` : ''}`
      : `Algumas promoções do Mercado Livre dão um <b>desconto extra</b> só para quem paga com o <b>saldo da conta Mercado Pago</b>.
         Agora nenhum item desta lista está nessa promoção, mas os preços são conferidos várias vezes ao dia e isso muda.`}
    Responda para ver os preços e o total certos para você.</p>
    ${mpExamples.length ? `<div><p style="font-weight:700;margin-bottom:8px">Exemplos desta lista</p><div class="ex">${mpExamples.map(exampleCard).join('')}</div></div>` : ''}
    <div class="choose"><button class="yes" data-mp="yes">Sim, tenho conta</button><button data-mp="no">Não tenho conta</button></div>
    <p style="font-weight:700;margin-top:4px">Entenda melhor</p>
    <div class="mock"><small>Como aparece na página do produto no Mercado Livre:</small><br>
      ${mpExamples[0] ? '' : '<small>(exemplo)</small><br>'}<span class="big">${mpExamples[0] ? brl(mpExamples[0].o.pay_price) : 'R$ 26,51'}</span> <span class="g">${esc((mpExamples[0] && mpExamples[0].o.pay_note) || 'com saldo no Mercado Pago')}</span><br>
      <small>ou ${mpExamples[0] ? brl(mpExamples[0].o.price) : 'R$ 33,14'} em outros meios de pagamento</small></div>
    <div class="faq">
      <details><summary>O que é o Mercado Pago?</summary><p>É a conta digital do próprio Mercado Livre. Quem já compra no Mercado Livre entra com o mesmo e-mail e a mesma senha.</p></details>
      <details><summary>Como eu uso esse desconto?</summary><p>Na hora de pagar, escolha pagar com o <b>saldo do Mercado Pago</b>. Se a conta estiver sem saldo, dá para colocar dinheiro na hora pelo app do Mercado Pago (por Pix, por exemplo) e depois pagar com ele.</p></details>
      <details><summary>E se eu não tiver conta?</summary><p>Tudo bem: você compra normalmente no Pix ou no cartão, e a lista mostra esses preços. A conta é grátis e pode ser criada pelo app do Mercado Pago${D.help_url ? '; se quiser, a gente te ajuda pelo WhatsApp' : ''}.</p></details>
    </div>
    <p class="note">Você pode trocar a resposta depois. Ela fica salva só neste aparelho. O preço final é sempre o do Mercado Livre na hora da compra.</p></div>`;
}
const st = i => {
  const it = D.items[i], s = S[i] || (S[i] = {inc: true, mine: false, k: null, opt: null, qty: 1, cart: false, open: false});
  if (!it.options.length) { s.opt = null; return s; }
  if (s.mine) {
    // Escolha da pessoa: segue o mesmo produto; se ele saiu da lista, volta para a opção mais barata.
    const j = s.k == null ? -1 : it.options.findIndex(o => o.key === s.k);
    if (s.k == null) s.opt = null;
    else if (j < 0) { s.mine = false; s.cart = false; }
    else s.opt = j;
  }
  if (!s.mine) {
    const j = Math.min(it.default || 0, it.options.length - 1);
    if (s.opt !== j) { s.opt = j; s.qty = it.options[j].qty || 1; }
  }
  return s;
};
const sections = [...new Set(D.items.map(i => i.section))];
let tab = sections.includes('coletivo') ? 'coletivo' : (sections[0] || '');
const LABEL = {coletivo: ['Coletivo', 'vai para a escola'], individual: ['Individual', 'fica com a criança']};
const nameOf = s => (LABEL[s] || [s || ''])[0];
const PH = '<svg viewBox="0 0 24 24" width="28" height="28" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round" aria-hidden="true"><path d="M4 20h16M6 16l10-10 3 3-10 10H6z"/></svg>';
function sum(section) {
  // n: itens escolhidos (entram no total); have: marcados "Já tenho"; priced: itens com preço.
  const r = {total: 0, n: 0, c: 0, priced: 0, all: 0, have: 0};
  D.items.forEach((it, i) => {
    if (it.section !== section) return;
    r.all++;
    if (!it.options.length) return;
    r.priced++;
    const s = st(i);
    if (!s.inc) { r.have++; return; }
    if (s.opt != null) { r.total += unit(it.options[s.opt]) * s.qty; r.n++; if (s.cart) r.c++; }
  });
  return r;
}
function card(it, i) {
  const meta = [it.requested ? 'Pedido: ' + esc(it.requested) : '', it.color ? 'Cor: ' + esc(it.color) : ''].filter(Boolean).join(' · ');
  const head = title => `<div class="info"><h3 class="name">${esc(it.name)}</h3>${meta ? `<p class="meta">${meta}</p>` : ''}${title}</div>`;
  const s = st(i), n = it.options.length;
  const pic = x => x && x.image ? `<img class="img" src="${esc(x.image)}" alt="" referrerpolicy="no-referrer" loading="lazy">` : `<span class="img ph">${PH}</span>`;
  if (!s.inc) return `<article class="card off">${pic(it.options[0])}${head('')}<div class="undo"><span>Você já tem este item.</span><button class="link" data-i="${i}" data-act="have">Desfazer</button></div></article>`;
  // Carrossel: cada opção é um cartão com foto, nome, preço e o anúncio; tocar escolhe.
  const carousel = `<div class="opts"><p class="ohint"><span><b>${n} ${n > 1 ? 'opções' : 'opção'}</b> · toque para escolher</span>${n > 2 ? '<span aria-hidden="true">deslize ›</span>' : ''}</p>
    <div class="orow" role="group" aria-label="Opções de ${esc(it.name)}">${it.options.map((x, j) =>
    `<button class="oc" aria-pressed="${j === s.opt}" data-i="${i}" data-opt="${j}">${x.image ? `<img class="oi" src="${esc(x.image)}" alt="" referrerpolicy="no-referrer" loading="lazy">` : `<span class="oi ph">${PH}</span>`}
      <span class="ol">${esc(x.label || 'Opção ' + (j + 1))}${x.coupon ? ' 🎟️' : ''}</span><b>${brl(unit(x) * (x.qty || 1))}</b><span class="ot">${esc(x.title)}</span></button>`).join('')}</div></div>`;
  if (s.opt == null || s.open) {
    // Ainda sem escolha (ou trocando): cartão compacto; o carrossel abre ao tocar em "Escolher".
    const low = Math.min(...it.options.map(x => unit(x) * (x.qty || 1)));
    const from = `<p class="from">${n > 1 ? `${n} opções · a partir de <b>${brl(low)}</b>` : `<b>${brl(low)}</b>`}</p>`;
    const open = s.open || n === 1;
    const acts = s.opt != null
      ? `<div class="acts"><button class="pick alt" data-i="${i}" data-act="open">Fechar sem trocar</button></div>`
      : `<div class="acts">${n === 1 ? '' : `<button class="pick${open ? ' alt' : ''}" data-i="${i}" data-act="open">${open ? 'Fechar opções' : 'Escolher opção'}</button>`}
        <span></span><button class="link" data-i="${i}" data-act="have">Já tenho</button></div>`;
    return `<article class="card picking">${pic(it.options[s.opt ?? 0])}${head(from)}${open ? carousel : ''}${acts}</article>`;
  }
  const o = it.options[s.opt], price = unit(o);
  const pct = o.original_price && o.original_price > price ? Math.round((1 - price / o.original_price) * 100) : 0;
  const each = s.qty > 1 ? brl(price) + ' cada' : '';
  const info = head(`<p class="prod"><b>${esc(o.label || 'Opção ' + (s.opt + 1))}:</b> ${esc(o.title)}</p>${o.coupon ? `<p class="cup">🎟️ ${esc(o.coupon)} · ative o cupom no anúncio antes de comprar</p>` : ''}`);
  return `<article class="card${s.cart ? ' done' : ''}">${pic(o)}${info}
    <div class="foot"><div class="qty"><button data-i="${i}" data-act="minus" aria-label="Diminuir quantidade">−</button><span>${s.qty}</span><button data-i="${i}" data-act="plus" aria-label="Aumentar quantidade">+</button></div>
    <div class="price">${pct >= 5 ? `<span class="was"><span class="pct">-${pct}%</span><s>${brl(o.original_price * s.qty)}</s></span>` : ''}<b>${brl(price * s.qty)}</b>${payLine(o, s.qty)}${each ? `<span class="each">${each}</span>` : ''}${o.qty_note && s.qty === o.qty ? `<span class="each">${esc(o.qty_note)}</span>` : ''}</div></div>
    <div class="acts"><a class="buy" href="${esc(o.url)}" target="_blank" rel="noopener sponsored">Comprar no Mercado Livre</a>
    <button class="tog" data-i="${i}" data-act="cart" aria-pressed="${s.cart}">${s.cart ? '✓ No carrinho' : 'Pus no carrinho'}</button>
    <button class="link" data-i="${i}" data-act="have">Já tenho</button>
    <div class="more">${n > 1 ? `<button class="link" data-i="${i}" data-act="open">Trocar opção</button>` : '<span></span>'}<button class="link" data-i="${i}" data-act="clear">Tirar do total</button></div></div></article>`;
}
function render() {
  mpGate();
  if (hasCoupon) document.getElementById('cupNote').hidden = false;
  const sums = Object.fromEntries(sections.map(s => [s, sum(s)]));
  document.getElementById('tabs').innerHTML = sections.length < 2 ? '' : sections.map(s =>
    `<button class="tab" role="tab" aria-selected="${s === tab}" data-tab="${s}"><span>${esc(nameOf(s))}</span><small><em>${esc((LABEL[s] || ['', ''])[1])} · </em>${brl(sums[s].total)}</small></button>`).join('');
  const cards = D.items.map((it, i) => it.section === tab && it.options.length ? card(it, i) : '').join('');
  // Itens ainda sem preço conferido: num bloco recolhido no fim, para a lista não ficar comprida.
  const waiting = D.items.filter(it => it.section === tab && !it.options.length);
  const noPrice = waiting.length ? `<details class="nopx"><summary>Ainda sem preço (${waiting.length})</summary><ul>${waiting.map(it =>
    `<li>${esc(it.name)}${it.requested ? ' · ' + esc(it.requested) : ''}</li>`).join('')}</ul><p>Estes itens ainda não entram no total. Os preços são conferidos várias vezes ao dia.</p></details>` : '';
  // O carrossel fica onde a pessoa deixou (redesenhar não volta para a primeira opção).
  const scrolled = {};
  document.querySelectorAll('.orow').forEach(r => { const b = r.querySelector('[data-i]'); if (b) scrolled[b.dataset.i] = r.scrollLeft; });
  document.getElementById('list').innerHTML = (cards + noPrice)
    || '<div class="empty"><b>A lista ainda está sendo preparada.</b><span class="label">Os preços estão sendo conferidos. Volte daqui a pouco.</span></div>';
  document.querySelectorAll('.orow').forEach(r => {
    const b = r.querySelector('[data-i]'); if (!b) return;
    if (scrolled[b.dataset.i] !== undefined) { r.scrollLeft = scrolled[b.dataset.i]; return; }
    const on = r.querySelector('[aria-pressed=true]');
    if (on && on.offsetLeft + on.offsetWidth > r.clientWidth) r.scrollLeft = on.offsetLeft - 14;
  });
  const t = sums[tab] || {total: 0, n: 0, c: 0, priced: 0, all: 0};
  const label = ['Seu orçamento', nameOf(tab)].filter(Boolean).join(' · ');
  const width = (t.n ? Math.round(t.c / t.n * 100) : 0) + '%';
  document.getElementById('sumTitle').textContent = label;
  document.getElementById('total').textContent = brl(t.total);
  const missing = t.priced - t.n - t.have;
  document.getElementById('count').textContent = t.n ? `${t.n} ${t.n === 1 ? 'item' : 'itens'} no total${missing > 0 ? ` · faltam ${missing}` : ' · lista completa'}` : 'Escolha as opções para somar o total';
  document.getElementById('cartLabel').textContent = t.c + ' de ' + t.n;
  document.getElementById('cartBar').style.width = width;
  document.getElementById('mbLabel').textContent = label;
  document.getElementById('mbTotal').textContent = brl(t.total);
  document.getElementById('mbCart').textContent = t.n ? t.c + ' de ' + t.n + ' no carrinho' : 'Escolha as opções';
  document.getElementById('mbBar').style.width = width;
  const all = sections.reduce((a, s) => a + sums[s].total, 0);
  document.getElementById('split').innerHTML = sections.length < 2 ? '' : sections.map(s =>
    `<div class="row"><span>${esc(nameOf(s))}</span><span>${brl(sums[s].total)}</span></div>`).join('')
    + `<div class="row all"><span>Total da série</span><span>${brl(all)}</span></div>`;
}
document.addEventListener('click', e => {
  const t = e.target.closest('[data-tab],[data-opt],[data-act],[data-mp]');
  if (!t) return;
  if (t.dataset.mp !== undefined) { MP = t.dataset.mp; try { localStorage.setItem('orcamento:mercado-pago', MP); } catch (e) {} render(); window.scrollTo({top: 0}); return; }
  if (t.dataset.tab) { tab = t.dataset.tab; render(); window.scrollTo({top: document.getElementById('tabs').offsetTop - 4}); return; }
  const i = Number(t.dataset.i), s = st(i), act = t.dataset.act;
  const mine = () => { s.mine = true; s.k = s.opt == null ? null : D.items[i].options[s.opt].key; };
  if (t.dataset.opt) { s.opt = Number(t.dataset.opt); s.qty = D.items[i].options[s.opt].qty || 1; s.open = false; mine(); }
  if (act === 'open') s.open = !s.open;
  if (act === 'clear') { s.opt = null; s.cart = false; s.open = false; mine(); }
  if (act === 'minus') { s.qty = Math.max(1, s.qty - 1); mine(); }
  if (act === 'plus') { s.qty = s.qty + 1; mine(); }
  if (act === 'cart') s.cart = !s.cart;
  if (act === 'have') { s.inc = !s.inc; if (!s.inc) s.cart = false; }
  save(); render();
});
render();
// No celular, a barra de baixo some quando o resumo completo já está na tela.
if ('IntersectionObserver' in window) new IntersectionObserver(es => es.forEach(e =>
  document.querySelector('.mbar').classList.toggle('hide', e.isIntersecting))).observe(document.getElementById('sum'));
</script>
</body>
</html>
"""
