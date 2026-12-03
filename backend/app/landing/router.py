"""Páginas de grupo no painel: criar, enviar o .zip do site, ligar o Pixel e a API de Conversões e ver os números."""
import os
from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session
from app.core.deps import require_user
from app.database.session import get_db
from app.landing import service
from app.landing.public import post_to_meta, stats
from app.models.landing import LandingEvent, LandingFile, LandingPage
from app.models.user import User

router = APIRouter(prefix="/api/landing-pages", tags=["landing-pages"])


class PageIn(BaseModel):
    slug: str = Field(min_length=3, max_length=60)
    title: str = Field(default="", max_length=160)
    group_name: str = Field(default="", max_length=160)
    invite_url: str = Field(default="", max_length=500)
    pixel_id: str = Field(default="", max_length=30)
    # Vazio mantém o token salvo; "-" apaga.
    capi_token: str = Field(default="", max_length=1000)
    test_event_code: str = Field(default="", max_length=40)
    lead_event: str = Field(default="Lead", max_length=40)
    active: bool = True

    @model_validator(mode="after")
    def check(self):
        self.slug = service.slugify(self.slug)
        if not service.valid_slug(self.slug):
            raise ValueError("Endereço inválido: use letras, números e hífen (ex.: casa)")
        self.invite_url = self.invite_url.strip()
        if self.invite_url and not service.valid_invite(self.invite_url):
            raise ValueError("O convite precisa ser um link https://chat.whatsapp.com/... ou https://wa.me/...")
        self.pixel_id = self.pixel_id.strip()
        if not service.valid_pixel(self.pixel_id):
            raise ValueError("O ID do Pixel (conjunto de dados) tem só números, como 123456789012345")
        if self.lead_event not in service.EVENTS:
            raise ValueError("Evento do clique inválido")
        self.capi_token, self.test_event_code = self.capi_token.strip(), self.test_event_code.strip()
        return self


def public_base() -> str:
    return os.getenv("APP_PUBLIC_URL", "http://localhost:8000").rstrip("/")


def _read(db: Session, page: LandingPage) -> dict:
    files = db.execute(select(LandingFile.path, LandingFile.size).where(LandingFile.page_id == page.id)
                       .order_by(LandingFile.path)).all()
    return {"id": page.id, "slug": page.slug, "title": page.title, "group_name": page.group_name, "invite_url": page.invite_url,
            "pixel_id": page.pixel_id, "has_capi_token": bool(page.capi_token), "test_event_code": page.test_event_code,
            "lead_event": page.lead_event, "active": page.active, "url": f"{public_base()}/grupo/{page.slug}/",
            "files": [{"path": p, "size": s} for p, s in files], "updated_at": page.updated_at}


def _own(db: Session, user: User, page_id: int) -> LandingPage:
    page = db.get(LandingPage, page_id)
    if page is None or page.owner_id != user.id:
        raise HTTPException(404, "Página não encontrada")
    return page


def _apply(db: Session, page: LandingPage, data: PageIn) -> None:
    other = db.scalar(select(LandingPage.id).where(LandingPage.slug == data.slug, LandingPage.id != (page.id or 0)))
    if other:
        raise HTTPException(409, f'Já existe uma página com o endereço "{data.slug}"')
    for name in ("slug", "title", "group_name", "invite_url", "pixel_id", "test_event_code", "lead_event", "active"):
        setattr(page, name, getattr(data, name))
    if data.capi_token == "-":
        page.capi_token = ""
    elif data.capi_token:
        page.capi_token = data.capi_token


@router.get("")
def list_pages(response: Response, db: Session = Depends(get_db), user: User = Depends(require_user)):
    rows = list(db.scalars(select(LandingPage).where(LandingPage.owner_id == user.id).order_by(LandingPage.id)))
    response.headers["X-Total-Count"] = str(len(rows))
    out = []
    for page in rows:
        item = _read(db, page)
        item["last_7d"] = stats(db, page.id, 7, _zone())["totals"]
        out.append(item)
    return out


def _zone():
    from app.searches.service import local_zone
    return local_zone()


@router.post("", status_code=201)
def create_page(data: PageIn, db: Session = Depends(get_db), user: User = Depends(require_user)):
    page = LandingPage(owner_id=user.id)
    _apply(db, page, data)
    db.add(page)
    db.commit()
    return _read(db, page)


@router.put("/{page_id}")
def update_page(page_id: int, data: PageIn, db: Session = Depends(get_db), user: User = Depends(require_user)):
    page = _own(db, user, page_id)
    _apply(db, page, data)
    db.commit()
    return _read(db, page)


@router.delete("/{page_id}", status_code=204)
def delete_page(page_id: int, db: Session = Depends(get_db), user: User = Depends(require_user)):
    db.delete(_own(db, user, page_id))
    db.commit()


@router.post("/{page_id}/files")
async def upload_site(page_id: int, file: UploadFile = File(...), db: Session = Depends(get_db), user: User = Depends(require_user)):
    """Troca todos os arquivos da página pelos do .zip. Sem convite salvo, usa o link chat.whatsapp.com da página."""
    page = _own(db, user, page_id)
    data = await file.read(service.MAX_ZIP_BYTES + 1)
    try:
        files = service.read_zip(data)
    except service.PageError as exc:
        raise HTTPException(422, str(exc))
    db.execute(delete(LandingFile).where(LandingFile.page_id == page.id))
    for f in files:
        db.add(LandingFile(page_id=page.id, path=f.path, content_type=f.content_type, size=len(f.data), data=f.data))
    index = next(f for f in files if f.path == "index.html").data.decode("utf-8", "replace")
    if not page.invite_url:
        page.invite_url = service.invite_in(index)
    if not page.title:
        page.title = service.title_in(index)
    page.updated_at = func.now()
    db.commit()
    db.refresh(page)
    return _read(db, page)


@router.get("/{page_id}/stats")
def page_stats(page_id: int, days: int = 30, db: Session = Depends(get_db), user: User = Depends(require_user)):
    page = _own(db, user, page_id)
    return stats(db, page.id, max(1, min(days, 365)), _zone())


@router.post("/{page_id}/test-meta")
def test_meta(page_id: int, db: Session = Depends(get_db), user: User = Depends(require_user)):
    """Manda um evento de teste pela API de Conversões. Com o código de teste, ele aparece em Gerenciador de
    Eventos > Testar eventos (sem entrar nos relatórios)."""
    page = _own(db, user, page_id)
    if not page.pixel_id or not page.capi_token:
        raise HTTPException(422, "Preencha o ID do Pixel e o token da API de Conversões.")
    event = service.meta_event(page.lead_event or "Lead", service.new_event_id("test"), f"{public_base()}/grupo/{page.slug}/",
                               "", "Autopost (teste da API de Conversões)", content_name=page.group_name or page.title)
    error = post_to_meta(page.pixel_id, page.capi_token, event, page.test_event_code)
    if error:
        raise HTTPException(502, error)
    return {"ok": True, "test_event_code": page.test_event_code}


@router.post("/{page_id}/reset-stats")
def reset_stats(page_id: int, db: Session = Depends(get_db), user: User = Depends(require_user)):
    page = _own(db, user, page_id)
    gone = db.execute(delete(LandingEvent).where(LandingEvent.page_id == page.id)).rowcount
    db.commit()
    return {"deleted": gone}
