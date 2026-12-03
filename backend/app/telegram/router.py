"""Rotas do Telegram: conta (canais privados), canais copiados, mensagens recebidas e o trabalho da extensão."""
import json
from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from app.core.deps import require_user
from app.database.session import get_db
from app.models.publication import Publication
from app.models.telegram import TelegramAccount, TelegramItem, TelegramSource
from app.models.user import User
from app.schemas.product import BrowserCapture
from app.telegram import client as tg
from app.telegram import service
from app.telegram.parsing import channel_username

router = APIRouter(prefix="/api/telegram", tags=["telegram"])


# --- Conta ---------------------------------------------------------------------------------------

def _account(db: Session, user: User) -> TelegramAccount:
    account = db.scalar(select(TelegramAccount).where(TelegramAccount.owner_id == user.id))
    if account is None:
        account = TelegramAccount(owner_id=user.id)
        db.add(account)
        db.flush()
    return account


def _account_read(account: TelegramAccount | None) -> dict:
    phone = account.phone if account else ""
    return {"configured": tg.credentials() is not None, "status": account.status if account else "none",
            "phone": (phone[:4] + "•" * max(0, len(phone) - 6) + phone[-2:]) if len(phone) > 6 else phone,
            "display_name": account.display_name if account else ""}


class PhoneIn(BaseModel):
    phone: str = Field(min_length=8, max_length=20)

    @field_validator("phone")
    @classmethod
    def clean(cls, v: str) -> str:
        digits = "".join(c for c in v if c.isdigit())
        if len(digits) < 10:
            raise ValueError("Número inválido. Use DDI e DDD, ex.: +55 11 99999-9999")
        return "+" + digits


class ConfirmIn(BaseModel):
    code: str = Field(default="", max_length=10)
    password: str = Field(default="", max_length=200)


@router.get("/account")
def get_account(db: Session = Depends(get_db), user: User = Depends(require_user)):
    return _account_read(db.scalar(select(TelegramAccount).where(TelegramAccount.owner_id == user.id)))


@router.post("/account/code")
def send_code(data: PhoneIn, db: Session = Depends(get_db), user: User = Depends(require_user)):
    try:
        session, code_hash = tg.send_code(data.phone)
    except tg.TelegramError as exc:
        raise HTTPException(422, str(exc))
    account = _account(db, user)
    account.phone, account.session, account.phone_code_hash, account.status = data.phone, session, code_hash, "code_sent"
    db.commit()
    return _account_read(account)


@router.post("/account/confirm")
def confirm(data: ConfirmIn, db: Session = Depends(get_db), user: User = Depends(require_user)):
    account = _account(db, user)
    if account.status not in ("code_sent", "password"):
        raise HTTPException(409, "Peça o código primeiro.")
    if not data.code.strip() and not data.password:
        raise HTTPException(422, "Digite o código que chegou no Telegram.")
    try:
        session, name, need_password = tg.sign_in(account.session, account.phone, data.code.strip(), account.phone_code_hash, data.password)
    except tg.TelegramError as exc:
        raise HTTPException(422, str(exc))
    account.session = session
    if need_password:
        account.status = "password"
    else:
        account.status, account.display_name, account.phone_code_hash = "connected", name[:160], ""
    db.commit()
    return _account_read(account)


@router.delete("/account")
def disconnect(db: Session = Depends(get_db), user: User = Depends(require_user)):
    account = db.scalar(select(TelegramAccount).where(TelegramAccount.owner_id == user.id))
    if account is not None:
        if account.status == "connected" and account.session:
            tg.log_out(account.session)
        db.delete(account)
        db.commit()
    return _account_read(None)


@router.get("/dialogs")
def list_dialogs(db: Session = Depends(get_db), user: User = Depends(require_user)):
    account = db.scalar(select(TelegramAccount).where(TelegramAccount.owner_id == user.id))
    if account is None or account.status != "connected":
        raise HTTPException(409, "Conecte sua conta do Telegram primeiro.")
    try:
        return tg.dialogs(account.session)
    except tg.TelegramError as exc:
        raise HTTPException(422, str(exc))


# --- Canais --------------------------------------------------------------------------------------

class SourceIn(BaseModel):
    kind: str = Field(default="public", pattern="^(public|private|whatsapp)$")
    channel: str = Field(min_length=2, max_length=200)
    title: str = Field(default="", max_length=200)
    groups: list[str] = Field(default_factory=list, max_length=30)
    active: bool = True
    max_per_day: int = Field(default=20, ge=1, le=200)
    gap_minutes: int = Field(default=15, ge=0, le=720)
    start_hour: int = Field(default=8, ge=0, le=23)
    end_hour: int = Field(default=22, ge=1, le=24)
    block_words: str = Field(default="", max_length=4000)
    mode: str = Field(default="instant", pattern="^(instant|daily)$")

    @model_validator(mode="after")
    def check(self):
        if self.end_hour <= self.start_hour:
            raise ValueError("O horário final precisa ser depois do inicial")
        self.groups = list(dict.fromkeys(g.strip()[:160] for g in self.groups if g.strip()))
        if self.kind == "whatsapp":
            self.channel = " ".join(self.channel.split())[:160]
            if any(g.casefold() == self.channel.casefold() for g in self.groups):
                raise ValueError("O grupo de origem não pode receber as próprias ofertas")
        elif self.kind == "public":
            name = channel_username(self.channel)
            if not name:
                raise ValueError("Canal público inválido. Use @nome ou o link t.me/nome")
            self.channel = name
        elif not self.channel.startswith(("channel:", "chat:")):
            raise ValueError("Escolha o canal privado na lista da sua conta")
        return self


def _late_minutes(s: TelegramSource) -> int | None:
    """Minutos sem leitura além do esperado (None = em dia ou pausado). Grupo do WhatsApp: a cada 5 min
    pela extensão; canal do Telegram: a cada 2 min pelo servidor."""
    if not s.active:
        return None
    history = service.read_history(s)
    last = service.as_utc(datetime.fromisoformat(history[0]["at"])) if history else service.as_utc(s.created_at)
    if last is None:
        return None
    allowed = 15 if s.kind == "whatsapp" else 10
    minutes = int((service.now() - last).total_seconds() // 60)
    return minutes if minutes > allowed else None


def _source_read(s: TelegramSource, counts: dict[str, int]) -> dict:
    history = service.read_history(s)
    return {"read_log": history, "last_read_at": history[0]["at"] if history else None, "late_minutes": _late_minutes(s),
            "id": s.id, "kind": s.kind, "channel": s.channel, "title": s.title, "groups": service.groups_of(s), "active": s.active,
            "max_per_day": s.max_per_day, "gap_minutes": s.gap_minutes, "start_hour": s.start_hour, "end_hour": s.end_hour,
            "block_words": s.block_words, "last_checked_at": s.last_checked_at, "last_error": s.last_error, "last_result": s.last_result or "",
            "mode": s.mode or "instant", "last_24h": counts}


def _own_source(db: Session, user: User, source_id: int) -> TelegramSource:
    source = db.get(TelegramSource, source_id)
    if source is None or source.owner_id != user.id:
        raise HTTPException(404, "Canal não encontrado")
    return source


@router.get("/today")
def today(db: Session = Depends(get_db), user: User = Depends(require_user)):
    """Distribuição de hoje dos canais "como campanha": por grupo, quantas ofertas esperam horário,
    quantas já entraram na fila e o próximo horário livre (agenda do grupo)."""
    return service.daily_overview(db, user.id)


@router.get("/sources")
def list_sources(db: Session = Depends(get_db), user: User = Depends(require_user)):
    rows = list(db.scalars(select(TelegramSource).where(TelegramSource.owner_id == user.id).order_by(TelegramSource.id)))
    counts = service.counts_by_status(db, [s.id for s in rows])
    return [_source_read(s, counts.get(s.id, {})) for s in rows]


def _apply(source: TelegramSource, data: SourceIn) -> None:
    if source.channel != data.channel:
        source.last_message_id = 0      # canal novo: a primeira leitura só marca onde parou
        if source.id:
            source.created_at = service.now()   # grupo do WhatsApp trocado: o histórico do grupo novo fica de fora
    for name in ("kind", "channel", "active", "max_per_day", "gap_minutes", "start_hour", "end_hour", "block_words", "mode"):
        setattr(source, name, getattr(data, name))
    source.title = data.title.strip() or source.title or data.channel
    source.groups = json.dumps(data.groups, ensure_ascii=False)


@router.post("/sources", status_code=201)
def create_source(data: SourceIn, db: Session = Depends(get_db), user: User = Depends(require_user)):
    if db.scalar(select(TelegramSource.id).where(TelegramSource.owner_id == user.id, TelegramSource.channel == data.channel)):
        raise HTTPException(409, "Este canal já está na lista")
    if data.kind == "private":
        account = db.scalar(select(TelegramAccount).where(TelegramAccount.owner_id == user.id))
        if account is None or account.status != "connected":
            raise HTTPException(409, "Conecte sua conta do Telegram para copiar canais privados.")
    source = TelegramSource(owner_id=user.id)
    _apply(source, data)
    db.add(source)
    db.flush()
    if source.kind != "whatsapp":
        service.poll_source(db, source)  # confere o canal agora e marca a última mensagem
    db.commit()
    return _source_read(source, {})


@router.put("/sources/{source_id}")
def update_source(source_id: int, data: SourceIn, db: Session = Depends(get_db), user: User = Depends(require_user)):
    source = _own_source(db, user, source_id)
    _apply(source, data)
    db.commit()
    return _source_read(source, service.counts_by_status(db, [source.id]).get(source.id, {}))


@router.delete("/sources/{source_id}", status_code=204)
def delete_source(source_id: int, db: Session = Depends(get_db), user: User = Depends(require_user)):
    """Apaga o canal e o histórico de mensagens dele. As publicações já criadas continuam na Fila."""
    db.delete(_own_source(db, user, source_id))
    db.commit()


@router.post("/sources/{source_id}/check")
def check_now(source_id: int, db: Session = Depends(get_db), user: User = Depends(require_user)):
    source = _own_source(db, user, source_id)
    if source.kind == "whatsapp":
        source.last_checked_at = None    # a extensão abre o grupo na próxima volta (até 30 s)
        db.commit()
        return {"created": 0, "error": "", "waiting_extension": True}
    created = service.poll_source(db, source)
    db.commit()
    return {"created": created, "error": source.last_error, "result": source.last_result}


class WaMessage(BaseModel):
    id: str = Field(default="", max_length=300)
    text: str = Field(default="", max_length=8000)
    links: list[str] = Field(default_factory=list, max_length=20)
    stamp: str = Field(default="", max_length=60)


class WaRead(BaseModel):
    messages: list[WaMessage] = Field(default_factory=list, max_length=200)
    error: str = Field(default="", max_length=1000)


@router.get("/whatsapp/due")
def whatsapp_due(source: int | None = None, db: Session = Depends(get_db), user: User = Depends(require_user)):
    """Próximo grupo do WhatsApp de origem para a extensão ler (ou null). `source` = "Ler agora" deste grupo."""
    source = service.whatsapp_due(db, user.id, source)
    if source is None:
        return None
    db.commit()
    return {"id": source.id, "group": source.channel}


@router.post("/sources/{source_id}/messages")
def whatsapp_messages(source_id: int, data: WaRead, db: Session = Depends(get_db), user: User = Depends(require_user)):
    """A extensão leu o grupo de origem: guarda os links novos e agenda nos grupos de destino."""
    source = _own_source(db, user, source_id)
    if source.kind != "whatsapp":
        raise HTTPException(409, "Este canal não é um grupo do WhatsApp")
    if data.error:
        service.log_read(source, data.error, ok=False)
        db.commit()
        return {"created": 0, "ok": False, "result": data.error}
    created = service.ingest_whatsapp(db, source, [m.model_dump() for m in data.messages])
    db.commit()
    return {"created": created, "ok": True, "result": source.last_result}


# --- Mensagens recebidas -------------------------------------------------------------------------

def _item_read(i: TelegramItem, titles: dict[int, str], pubs: dict[int, tuple[str, str, object]] | None = None) -> dict:
    ids = json.loads(i.publication_ids or "[]")
    sent_to = [{"group": pubs[p][0], "status": pubs[p][1], "at": pubs[p][2], "publication_id": p} for p in ids if pubs and p in pubs]
    return {"sent_to": sent_to, "id": i.id, "source_id": i.source_id, "source": titles.get(i.source_id, ""), "message_id": i.message_id,
            "text": i.text, "link": i.link, "product_url": i.product_url, "status": i.status, "detail": i.detail,
            "attempts": i.attempts, "product_id": i.product_id, "publication_ids": json.loads(i.publication_ids or "[]"),
            "posted_at": i.posted_at, "created_at": i.created_at}


def _own_ids(db: Session, user: User) -> list[int]:
    return list(db.scalars(select(TelegramSource.id).where(TelegramSource.owner_id == user.id)))


@router.get("/items")
def list_items(response: Response, source: int | None = None, status: str | None = None, group: str | None = None,
               today: bool = False, limit: int = Query(default=50, ge=1, le=200), offset: int = Query(default=0, ge=0),
               db: Session = Depends(get_db), user: User = Depends(require_user)):
    """Mensagens recebidas. `group` = só as dos canais que mandam para esse grupo; `today` = só as de hoje."""
    own = _own_ids(db, user)
    if group:
        wanted = group.strip().casefold()
        own = [s.id for s in db.scalars(select(TelegramSource).where(TelegramSource.id.in_(own)))
               if any(g.casefold() == wanted for g in service.groups_of(s))]
    stmt = select(TelegramItem).where(TelegramItem.source_id.in_(own))
    if today:
        stmt = stmt.where(TelegramItem.created_at >= service.day_start(service.now()))
    if source:
        stmt = stmt.where(TelegramItem.source_id == source)
    if status:
        stmt = stmt.where(TelegramItem.status.in_(status.split(",")))
    response.headers["X-Total-Count"] = str(db.scalar(select(func.count()).select_from(stmt.subquery())))
    rows = list(db.scalars(stmt.order_by(TelegramItem.created_at.desc(), TelegramItem.id.desc()).offset(offset).limit(limit)))
    titles = dict(db.execute(select(TelegramSource.id, TelegramSource.title).where(TelegramSource.id.in_(own))).all())
    pub_ids = {p for i in rows for p in json.loads(i.publication_ids or "[]")}
    pubs = {pid: (g, st, at) for pid, g, st, at in db.execute(
        select(Publication.id, Publication.group_name, Publication.status, func.coalesce(Publication.sent_at, Publication.scheduled_at))
        .where(Publication.id.in_(pub_ids)))} if pub_ids else {}
    return [_item_read(i, titles, pubs) for i in rows]


class ItemIds(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=200)


def _own_items(db: Session, user: User, ids: list[int]) -> list[TelegramItem]:
    return list(db.scalars(select(TelegramItem).where(TelegramItem.id.in_(ids), TelegramItem.source_id.in_(_own_ids(db, user)))))


@router.post("/items/retry")
def retry_items(data: ItemIds, db: Session = Depends(get_db), user: User = Depends(require_user)):
    """Volta para a fila de leitura as que falharam ou ficaram de fora (ex.: fora do horário)."""
    changed = 0
    for item in _own_items(db, user, data.ids):
        if item.status in ("failed", "skipped"):
            item.status, item.attempts, item.detail = "waiting", 0, ""
            item.created_at = service.now()     # conta como nova (não cai na regra de oferta antiga)
            changed += 1
    db.commit()
    return {"updated": changed}


@router.post("/items/ignore")
def ignore_items(data: ItemIds, db: Session = Depends(get_db), user: User = Depends(require_user)):
    changed = 0
    for item in _own_items(db, user, data.ids):
        if item.status in ("waiting", "failed", "ready"):
            item.status, item.detail = "skipped", "Ignorada por você"
            changed += 1
    db.commit()
    return {"updated": changed}


# --- Trabalho da extensão ------------------------------------------------------------------------

@router.get("/due")
def due(db: Session = Depends(get_db), user: User = Depends(require_user)):
    """Próximo link para a extensão abrir no Chrome e ler o produto (ou null)."""
    item = service.next_due(db, user.id)
    db.commit()
    if item is None:
        return None
    return {"id": item.id, "url": item.link, "product_url": item.product_url}


class ItemCapture(BrowserCapture):
    canonical_url: str = Field(default="", max_length=2048)


class ItemFailure(BaseModel):
    error: str = Field(default="Falha na leitura", max_length=2000)


def _capturing(db: Session, user: User, item_id: int) -> TelegramItem:
    items = _own_items(db, user, [item_id])
    if not items:
        raise HTTPException(404, "Mensagem não encontrada")
    if items[0].status != "capturing":
        raise HTTPException(409, "Esta mensagem não está mais esperando leitura")
    return items[0]


@router.post("/items/{item_id}/capture")
def capture(item_id: int, data: ItemCapture, db: Session = Depends(get_db), user: User = Depends(require_user)):
    item = _capturing(db, user, item_id)
    if not data.title.strip() and data.price is None and data.available:
        service.capture_failed(item, "A página não trouxe nome nem preço do produto")
    else:
        service.apply_capture(db, item, data)
    db.commit()
    return {"status": item.status, "detail": item.detail, "product_id": item.product_id}


@router.post("/items/{item_id}/failed")
def failed(item_id: int, data: ItemFailure, db: Session = Depends(get_db), user: User = Depends(require_user)):
    item = _capturing(db, user, item_id)
    service.capture_failed(item, data.error)
    db.commit()
    return {"status": item.status}
