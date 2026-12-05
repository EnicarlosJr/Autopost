"""Listas escolares: cadastro da lista da série, escolha dos produtos de cada opção,
conferência automática de preço (pela extensão) e a página de orçamento para os pais."""
import re
import unicodedata
from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field, HttpUrl
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from app.core.deps import require_user
from app.database.session import get_db
from app.models.product import Product
from app.models.school import SchoolItemSearch, SchoolList, SchoolListItem, SchoolListOption, SchoolVisitor
from app.models.user import User
from app.products.service import add_note
from app.products.sources import BROWSER_NOTICE, marketplace_of, needs_browser
from app.products.urls import normalize_product_url
from app.publications.service import main_rule
from app.school_lists import service

router = APIRouter(prefix="/api/school-lists", tags=["school-lists"])


class ListWrite(BaseModel):
    school: str = Field(default="", max_length=160)
    grade: str = Field(min_length=1, max_length=80)
    year: int = Field(default=2027, ge=2020, le=2100)
    notes: str = Field(default="", max_length=5000)
    refresh_hours: int = Field(default=12, ge=1, le=168)
    public: bool = False
    turmas: list[str] = Field(default_factory=list, max_length=30)
    contact: str = Field(default="", max_length=200)

class ItemWrite(BaseModel):
    section: str = Field(default="coletivo", pattern="^(coletivo|individual)$")
    name: str = Field(min_length=1, max_length=300)
    requested: str = Field(default="", max_length=120)
    color: str = Field(default="", max_length=160)

class ItemPatch(BaseModel):
    section: str | None = Field(default=None, pattern="^(coletivo|individual)$")
    name: str | None = Field(default=None, min_length=1, max_length=300)
    requested: str | None = Field(default=None, max_length=120)
    color: str | None = Field(default=None, max_length=160)
    position: int | None = Field(default=None, ge=0, le=100000)
    linked: bool | None = None          # editar junto com os iguais das outras listas

class ImportText(BaseModel):
    section: str = Field(default="coletivo", pattern="^(coletivo|individual)$")
    text: str = Field(min_length=1, max_length=20000)

class OptionWrite(BaseModel):
    """Cole o link do anúncio (de preferência a página de catálogo /p/MLB…) ou aponte um produto já cadastrado."""
    url: HttpUrl | None = None
    product_id: int | None = None
    label: str = Field(default="", max_length=40)
    buy_qty: int | None = Field(default=None, ge=1, le=999)    # vazio: calculada pelo pedido da escola
    watch: bool = True

class OptionPatch(BaseModel):
    auto: bool | None = None                                  # False: fixar (o automático não troca)
    label: str | None = Field(default=None, max_length=40)
    buy_qty: int | None = Field(default=None, ge=1, le=999)   # digitar a quantidade a deixa manual
    qty_auto: bool | None = None                              # True: volta a calcular pelo pedido da escola
    watch: bool | None = None

class RefreshDone(BaseModel):
    error: str = Field(default="", max_length=500)
    # Conferência do link de afiliado feita pela extensão (None = não conferiu).
    link_ok: bool | None = None
    # A loja disse que o produto acabou ou o anúncio está pausado.
    unavailable: bool = False

class UseSuggestion(BaseModel):
    listing_id: int
    slot: int = Field(ge=0, le=2)

class DismissSuggestion(BaseModel):
    external_id: str = Field(min_length=3, max_length=40)

class SearchResults(BaseModel):
    items: list[dict] = Field(default_factory=list, max_length=600)
    error: str = Field(default="", max_length=500)


def _list(db: Session, user: User, list_id: int) -> SchoolList:
    row = db.get(SchoolList, list_id)
    if row is None or row.owner_id != user.id:
        raise HTTPException(404, "Lista não encontrada")
    return row

def _item(db: Session, user: User, item_id: int) -> SchoolListItem:
    item = db.get(SchoolListItem, item_id)
    if item is None:
        raise HTTPException(404, "Item não encontrado")
    _list(db, user, item.list_id)
    return item

def _next_position(db: Session, list_id: int, section: str) -> int:
    last = db.scalar(select(func.max(SchoolListItem.position)).where(SchoolListItem.list_id == list_id, SchoolListItem.section == section))
    return (last or 0) + 1


@router.get("")
def list_lists(db: Session = Depends(get_db), user: User = Depends(require_user)):
    rows = db.scalars(select(SchoolList).where(SchoolList.owner_id == user.id).order_by(SchoolList.year.desc(), SchoolList.school, SchoolList.grade))
    out = []
    for row in rows:
        detail = service.list_detail(db, row)
        detail.pop("items")
        detail["item_count"] = sum(v["items"] for v in detail["totals"].values())
        out.append(detail)
    return out

@router.post("", status_code=201)
def create_list(data: ListWrite, db: Session = Depends(get_db), user: User = Depends(require_user)):
    row = SchoolList(owner_id=user.id, school=data.school.strip(), grade=data.grade.strip(), year=data.year,
                     notes=data.notes, refresh_hours=data.refresh_hours, public=data.public,
                     turmas=service.clean_turmas(data.turmas), contact=data.contact.strip())
    db.add(row); db.commit(); db.refresh(row)
    return service.list_detail(db, row)

@router.get("/refresh/next")
def refresh_next(db: Session = Depends(get_db), user: User = Depends(require_user)):
    """Para a extensão: o próximo produto das listas com preço vencido (ou nada)."""
    product = service.next_refresh(db, user.id, service.school_refresh_times(db))
    if product is None:
        return {"product": None}
    return {"product": {"id": product.id, "url": product.original_url, "affiliate_url": product.affiliate_url}}

@router.post("/refresh/{product_id}/done")
def refresh_done(product_id: int, data: RefreshDone, db: Session = Depends(get_db), user: User = Depends(require_user)):
    product = db.get(Product, product_id)
    owned = db.scalar(select(func.count()).select_from(SchoolListOption)
                      .join(SchoolListItem, SchoolListItem.id == SchoolListOption.item_id)
                      .join(SchoolList, SchoolList.id == SchoolListItem.list_id)
                      .where(SchoolListOption.product_id == product_id, SchoolList.owner_id == user.id))
    if product is None or not owned:
        raise HTTPException(404, "Produto não está nas suas listas")
    service.finish_refresh(db, product_id, data.error.strip(), data.link_ok, data.unavailable)
    return {"ok": True}

class MpHelp(BaseModel):
    whatsapp: str = Field(default="", max_length=30)
    message: str = Field(default="", max_length=600)

class RefreshTimes(BaseModel):
    times: str = Field(default="", max_length=60)

@router.get("/settings/refresh")
def get_refresh_times(db: Session = Depends(get_db), user: User = Depends(require_user)):
    """Horários (de Brasília) em que começa a conferência automática dos preços das listas."""
    times = service.school_refresh_times(db)
    return {"times": service.format_refresh_times(times)}

@router.put("/settings/refresh")
def save_refresh_times(data: RefreshTimes, db: Session = Depends(get_db), user: User = Depends(require_user)):
    text = data.times.strip()
    times = service.parse_refresh_times(text)
    if text and not times:
        raise HTTPException(422, "Informe os horários assim: 6, 11, 16 (ou 6h, 11h30, 16h).")
    if len(times) > 8:
        raise HTTPException(422, "No máximo 8 horários por dia.")
    rule = main_rule(db)
    if rule is None:
        raise HTTPException(409, "Perfil não encontrado.")
    rule.school_refresh_times = ",".join(f"{h}:{m:02d}" if m else str(h) for h, m in times)
    db.commit()
    return get_refresh_times(db, user)

@router.get("/settings/mp-help")
def get_mp_help(db: Session = Depends(get_db), user: User = Depends(require_user)):
    """WhatsApp e mensagem do convite para quem não tem conta no Mercado Pago (página dos pais)."""
    rule = main_rule(db)
    return {"whatsapp": rule.mp_help_whatsapp if rule else "", "message": (rule.mp_help_message if rule else "") or "",
            "default_message": service.DEFAULT_MP_HELP_MESSAGE,
            "preview_url": service.whatsapp_link(rule.mp_help_whatsapp if rule else "", rule.mp_help_message if rule else "",
                                                 "Colégio Exemplo", "1º ano")}

@router.put("/settings/mp-help")
def save_mp_help(data: MpHelp, db: Session = Depends(get_db), user: User = Depends(require_user)):
    number = data.whatsapp.strip()
    if number and not service.whatsapp_number(number):
        raise HTTPException(422, "Informe o WhatsApp com DDD, ex.: (11) 99999-0000.")
    rule = main_rule(db)
    if rule is None:
        raise HTTPException(409, "Perfil não encontrado.")
    rule.mp_help_whatsapp = service.whatsapp_number(number) if number else ""
    rule.mp_help_message = data.message.strip()
    db.commit()
    return get_mp_help(db, user)

class Autopilot(BaseModel):
    enabled: bool

class Release(BaseModel):
    list_id: int | None = None

@router.get("/autopilot")
def autopilot(db: Session = Depends(get_db), user: User = Depends(require_user)):
    """Piloto automático: andamento da busca do dia e o que precisa de você (itens sem opção, fixadas que
    acabaram, opções principais sem link de afiliado). Já põe na fila a busca do dia, se chegou a hora."""
    service.queue_auto_searches(db, user.id)
    return service.autopilot_overview(db, user.id)

@router.put("/autopilot")
def save_autopilot(data: Autopilot, db: Session = Depends(get_db), user: User = Depends(require_user)):
    rule = main_rule(db)
    if rule is None:
        raise HTTPException(409, "Perfil não encontrado.")
    rule.school_autopilot = data.enabled
    db.commit()
    return service.autopilot_overview(db, user.id)

@router.post("/autopilot/run")
def run_autopilot(db: Session = Depends(get_db), user: User = Depends(require_user)):
    """Busca de novo todos os pedidos agora (sem esperar o dia seguinte)."""
    if not service.autopilot_on(db):
        raise HTTPException(409, "Ligue o piloto automático primeiro.")
    queued = service.queue_auto_searches(db, user.id, force=True)
    return {"queued": queued, **service.autopilot_overview(db, user.id)}

@router.post("/autopilot/release")
def release_options(data: Release, db: Session = Depends(get_db), user: User = Depends(require_user)):
    """Passa as opções fixadas (de uma lista ou de todas) para o automático."""
    if data.list_id is not None:
        _list(db, user, data.list_id)
    return {"released": service.release_options(db, user.id, data.list_id)}

@router.get("/products")
def list_products(db: Session = Depends(get_db), user: User = Depends(require_user)):
    """Todos os produtos usados nas suas listas, cada um uma vez, com as listas e os itens que usam."""
    return service.shared_products(db, user.id)

@router.post("/products/{product_id}/replace")
def replace_product(product_id: int, data: OptionWrite, db: Session = Depends(get_db), user: User = Depends(require_user)):
    """Troca um produto por outro em todas as suas listas de uma vez (mesma quantidade e nome da opção)."""
    options = service.owner_options(db, user.id, product_id)
    if not options:
        raise HTTPException(404, "Produto não está nas suas listas")
    new = _resolve_product(db, data)
    if new.id == product_id:
        return {"replaced": 0, "product_id": new.id}
    for option in options:
        option.product_id, option.last_error, option.refresh_claimed_at = new.id, "", None
        option.auto = False                      # trocado por você: fica fixado
    db.commit()
    return {"replaced": len(options), "product_id": new.id}

@router.get("/{list_id}")
def get_list(list_id: int, db: Session = Depends(get_db), user: User = Depends(require_user)):
    return service.list_detail(db, _list(db, user, list_id))

@router.put("/{list_id}")
def update_list(list_id: int, data: ListWrite, db: Session = Depends(get_db), user: User = Depends(require_user)):
    row = _list(db, user, list_id)
    row.school, row.grade, row.year = data.school.strip(), data.grade.strip(), data.year
    row.notes, row.refresh_hours = data.notes, data.refresh_hours
    row.public, row.turmas, row.contact = data.public, service.clean_turmas(data.turmas), data.contact.strip()
    db.commit()
    return service.list_detail(db, row)

@router.delete("/{list_id}", status_code=204)
def delete_list(list_id: int, db: Session = Depends(get_db), user: User = Depends(require_user)):
    """Apaga a lista, os itens e as opções. Os produtos continuam cadastrados em Produtos."""
    row = _list(db, user, list_id)
    item_ids = list(db.scalars(select(SchoolListItem.id).where(SchoolListItem.list_id == row.id)))
    if item_ids:
        db.query(SchoolListOption).filter(SchoolListOption.item_id.in_(item_ids)).delete(synchronize_session=False)
        db.query(SchoolListItem).filter(SchoolListItem.id.in_(item_ids)).delete(synchronize_session=False)
    db.delete(row); db.commit()

@router.post("/{list_id}/items", status_code=201)
def add_item(list_id: int, data: ItemWrite, db: Session = Depends(get_db), user: User = Depends(require_user)):
    row = _list(db, user, list_id)
    item = SchoolListItem(list_id=row.id, section=data.section, name=data.name.strip(), requested=data.requested.strip(),
                          color=data.color.strip(), position=_next_position(db, row.id, data.section))
    db.add(item); db.commit()
    return service.list_detail(db, row)

@router.post("/{list_id}/items/import")
def import_items(list_id: int, data: ImportText, db: Session = Depends(get_db), user: User = Depends(require_user)):
    """Cola a lista da escola como texto, um item por linha."""
    row = _list(db, user, list_id)
    parsed = service.parse_lines(data.text)
    if not parsed:
        raise HTTPException(422, "Nenhum item encontrado no texto. Use um item por linha.")
    position = _next_position(db, row.id, data.section)
    for offset, entry in enumerate(parsed):
        db.add(SchoolListItem(list_id=row.id, section=data.section, name=entry["name"], requested=entry["requested"], position=position + offset))
    db.commit()
    detail = service.list_detail(db, row)
    detail["imported"] = len(parsed)
    return detail

@router.patch("/items/{item_id}")
def update_item(item_id: int, data: ItemPatch, db: Session = Depends(get_db), user: User = Depends(require_user)):
    item = _item(db, user, item_id)
    for key, value in data.model_dump(exclude_unset=True).items():
        if value is not None:
            setattr(item, key, value.strip() if isinstance(value, str) else value)
    db.commit()
    return service.list_detail(db, _list(db, user, item.list_id))

@router.delete("/items/{item_id}")
def delete_item(item_id: int, db: Session = Depends(get_db), user: User = Depends(require_user)):
    item = _item(db, user, item_id)
    school_list = _list(db, user, item.list_id)
    db.query(SchoolListOption).filter(SchoolListOption.item_id == item.id).delete(synchronize_session=False)
    db.delete(item); db.commit()
    return service.list_detail(db, school_list)

def _resolve_product(db: Session, data: OptionWrite) -> Product:
    """O produto da opção: um já cadastrado, o mesmo link, o mesmo produto de catálogo (/p/MLB…) ou um novo."""
    if data.product_id is not None:
        product = db.get(Product, data.product_id)
        if product is None:
            raise HTTPException(404, "Produto não encontrado")
        return product
    if data.url is None:
        raise HTTPException(422, "Cole o link do produto ou escolha um produto cadastrado.")
    original = normalize_product_url(str(data.url))
    product = db.scalar(select(Product).where(Product.original_url == original))
    catalog = service.catalog_id(original)
    if product is None and catalog:
        # Mesmo produto de catálogo com outro link: reaproveita (uma leitura atualiza todas as listas).
        product = db.scalar(select(Product).where(Product.original_url.ilike(f"%/p/{catalog}"))
                            .order_by(Product.captured_at.desc().nullslast(), Product.id).limit(1))
    if product is None:
        # "pending" (e não "awaiting_browser"): a leitura pela extensão completa os dados sem gerar
        # publicação automática; produto de lista escolar só vira oferta quando você quiser.
        product = Product(original_url=original, affiliate_url=original, marketplace=marketplace_of(original), notes="", status="pending")
        if needs_browser(original):
            add_note(product, BROWSER_NOTICE)
        db.add(product); db.flush()
    return product

@router.put("/items/{item_id}/options/{slot}")
def set_option(item_id: int, slot: int, data: OptionWrite, db: Session = Depends(get_db), user: User = Depends(require_user)):
    """Define o produto de uma opção. Um link novo vira produto (a extensão completa nome, foto e preço).
    Com "Editar junto", os itens iguais das outras listas recebem a mesma opção."""
    item = _item(db, user, item_id)
    _check_slot(item, slot)
    product = _resolve_product(db, data)
    service.set_option(db, item, slot, product, data.label, data.buy_qty, data.watch)
    spread = service.spread_option(db, item, slot)
    # Produto novo na lista: procura o mesmo produto para as outras opções e um mais barato.
    service.queue_search(db, item, user.id, product.id, reason="nova_opcao")
    db.commit()
    detail = service.list_detail(db, _list(db, user, item.list_id))
    detail["product_id"], detail["spread"] = product.id, spread
    return detail

def _check_slot(item: SchoolListItem, slot: int) -> None:
    limit = service.max_slots(item.section)
    if not 0 <= slot < limit:
        raise HTTPException(422, f"Este item aceita no máximo {limit} opções.")

@router.post("/items/{item_id}/copy-from-same")
def copy_from_same(item_id: int, db: Session = Depends(get_db), user: User = Depends(require_user)):
    """Traz para este item as opções do mesmo item em outra lista."""
    item = _item(db, user, item_id)
    copied = service.copy_from_twin(db, item)
    if not copied:
        raise HTTPException(422, "Nenhum item igual com opções nas outras listas.")
    db.commit()
    detail = service.list_detail(db, _list(db, user, item.list_id))
    detail["copied"] = copied
    return detail

@router.post("/items/{item_id}/search")
def search_equivalents(item_id: int, db: Session = Depends(get_db), user: User = Depends(require_user)):
    """Procura no Mercado Livre (pela extensão) o mesmo produto em outras ofertas e marcas."""
    item = _item(db, user, item_id)
    service.queue_search(db, item, user.id, reason="manual")
    db.commit()
    return service.list_detail(db, _list(db, user, item.list_id))

@router.post("/items/{item_id}/suggestions/use")
def use_suggestion(item_id: int, data: UseSuggestion, db: Session = Depends(get_db), user: User = Depends(require_user)):
    item = _item(db, user, item_id)
    _check_slot(item, data.slot)
    try:
        product = service.use_suggestion(db, item, data.listing_id, data.slot)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    detail = service.list_detail(db, _list(db, user, item.list_id))
    detail["product_id"] = product.id
    return detail

@router.post("/items/{item_id}/suggestions/dismiss")
def dismiss_suggestion(item_id: int, data: DismissSuggestion, db: Session = Depends(get_db), user: User = Depends(require_user)):
    item = _item(db, user, item_id)
    service.dismiss_suggestion(db, item, data.external_id)
    return service.list_detail(db, _list(db, user, item.list_id))

@router.patch("/items/{item_id}/options/{slot}")
def update_option(item_id: int, slot: int, data: OptionPatch, db: Session = Depends(get_db), user: User = Depends(require_user)):
    item = _item(db, user, item_id)
    option = db.scalar(select(SchoolListOption).where(SchoolListOption.item_id == item.id, SchoolListOption.slot == slot))
    if option is None:
        raise HTTPException(404, "Opção não encontrada")
    changes = data.model_dump(exclude_unset=True)
    for key, value in changes.items():
        if value is not None:
            setattr(option, key, value.strip() if isinstance(value, str) else value)
    if changes.get("qty_auto") is True:
        option.qty_auto = True
    elif changes.get("buy_qty") is not None:
        option.qty_auto = False
    if changes.get("label") is not None or changes.get("watch") is not None or changes.get("auto") is not None:
        # Nome e conferência valem para os iguais com o mesmo produto; a quantidade é de cada lista.
        for twin in service.linked_twins(db, item):
            other = db.scalar(select(SchoolListOption).where(SchoolListOption.item_id == twin.id, SchoolListOption.slot == slot))
            if other is not None and other.product_id == option.product_id:
                if changes.get("label") is not None:
                    other.label = service.slot_label(twin.section, slot, option.label)
                if changes.get("watch") is not None:
                    other.watch = option.watch
                if changes.get("auto") is not None:
                    other.auto = option.auto
    db.commit()
    return service.list_detail(db, _list(db, user, item.list_id))

@router.post("/items/{item_id}/options/{slot}/veto")
def veto_option(item_id: int, slot: int, db: Session = Depends(get_db), user: User = Depends(require_user)):
    """"Não usar este": tira o anúncio do item e dos iguais, não deixa voltar e busca outro para a vaga."""
    item = _item(db, user, item_id)
    try:
        removed = service.veto_option(db, item, slot, user.id)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    detail = service.list_detail(db, _list(db, user, item.list_id))
    detail["removed"] = removed
    return detail

@router.delete("/items/{item_id}/options/{slot}")
def delete_option(item_id: int, slot: int, db: Session = Depends(get_db), user: User = Depends(require_user)):
    item = _item(db, user, item_id)
    option = db.scalar(select(SchoolListOption).where(SchoolListOption.item_id == item.id, SchoolListOption.slot == slot))
    if option is not None:
        service.spread_removal(db, item, slot, option.product_id)
        db.delete(option)
    db.commit()
    return service.list_detail(db, _list(db, user, item.list_id))

@router.get("/{list_id}/page.html")
def export_page(list_id: int, db: Session = Depends(get_db), user: User = Depends(require_user)):
    """Página de orçamento para os pais, pronta para publicar no seu site (um arquivo só)."""
    row = _list(db, user, list_id)
    detail = service.list_detail(db, row)
    rule = main_rule(db)
    disclosure = (getattr(rule, "disclosure_text", "") or "#publi") if rule else "#publi"
    oldest = service.aware(min((p.captured_at for p in db.scalars(
        select(Product).join(SchoolListOption, SchoolListOption.product_id == Product.id)
        .join(SchoolListItem, SchoolListItem.id == SchoolListOption.item_id)
        .where(SchoolListItem.list_id == row.id, Product.captured_at.is_not(None)))), default=None))
    body = service.render_page(detail, disclosure, oldest)
    name = re.sub(r"[^a-z0-9]+", "-", unicodedata.normalize("NFKD", f"orcamento {row.grade} {row.year}").encode("ascii", "ignore").decode().lower()).strip("-")
    return Response(body, media_type="text/html; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}.html"'})


# ------------------------------------------------------------------ responsáveis (quem se identificou na página pública)

visitors_router = APIRouter(prefix="/api/school-visitors", tags=["school-lists"])

class VisitorIds(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=200)

def _visitors_query(user: User, list_id: int | None, q: str | None):
    stmt = select(SchoolVisitor).where(SchoolVisitor.owner_id == user.id)
    if list_id: stmt = stmt.where(SchoolVisitor.list_id == list_id)
    if q: stmt = stmt.where(SchoolVisitor.student_name.ilike(f"%{q.strip()}%"))
    return stmt

def _visitor_read(v: SchoolVisitor) -> dict:
    return {"id": v.id, "list_id": v.list_id, "school": v.school, "student_name": v.student_name, "turma": v.turma,
            "visits": v.visits, "created_at": service.aware(v.created_at).isoformat() if v.created_at else None,
            "last_seen_at": service.aware(v.last_seen_at).isoformat() if v.last_seen_at else None}

@visitors_router.get("")
def list_visitors(response: Response, list_id: int | None = None, q: str | None = None, limit: int = 50, offset: int = 0,
                  db: Session = Depends(get_db), user: User = Depends(require_user)):
    stmt = _visitors_query(user, list_id, q)
    response.headers["X-Total-Count"] = str(db.scalar(select(func.count()).select_from(stmt.subquery())))
    rows = db.scalars(stmt.order_by(SchoolVisitor.last_seen_at.desc(), SchoolVisitor.id.desc()).offset(max(0, offset)).limit(max(1, min(limit, 200))))
    return [_visitor_read(v) for v in rows]

@visitors_router.get("/export.csv")
def export_visitors(list_id: int | None = None, q: str | None = None, db: Session = Depends(get_db), user: User = Depends(require_user)):
    import csv, io
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";")
    writer.writerow(["Aluno", "Turma", "Escola", "Acessos", "Primeiro acesso", "Último acesso"])
    for v in db.scalars(_visitors_query(user, list_id, q).order_by(SchoolVisitor.turma, SchoolVisitor.student_name)):
        r = _visitor_read(v)
        writer.writerow([r["student_name"], r["turma"], r["school"], r["visits"], r["created_at"], r["last_seen_at"]])
    return Response("\ufeff" + buffer.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="responsaveis.csv"'})

@visitors_router.post("/bulk/delete")
def delete_visitors(data: VisitorIds, db: Session = Depends(get_db), user: User = Depends(require_user)):
    """Exclui os registros (pedido do responsável ou limpeza). O cookie no navegador deixa de valer."""
    rows = list(db.scalars(select(SchoolVisitor).where(SchoolVisitor.owner_id == user.id, SchoolVisitor.id.in_(data.ids))))
    for v in rows:
        db.delete(v)
    db.commit()
    return {"deleted": len(rows)}


searches_router = APIRouter(prefix="/api/school-searches", tags=["school-lists"])

@searches_router.get("/due")
def search_due(db: Session = Depends(get_db), user: User = Depends(require_user)):
    """Para a extensão: a próxima busca de equivalentes (ou nada). Põe na fila a busca diária do piloto automático."""
    service.queue_auto_searches(db, user.id)
    found = service.next_search(db, user.id)
    if found is None:
        return None
    search, terms = found
    return {"id": search.id, "item_id": search.item_id, "terms": terms}

@searches_router.post("/{search_id}/results")
def search_results(search_id: int, data: SearchResults, db: Session = Depends(get_db), user: User = Depends(require_user)):
    search = db.get(SchoolItemSearch, search_id)
    if search is None or search.owner_id != user.id:
        raise HTTPException(404, "Busca não encontrada")
    search = service.receive_search(db, search, data.items, data.error.strip())
    return {"id": search.id, "status": search.status, "result_count": search.result_count}
