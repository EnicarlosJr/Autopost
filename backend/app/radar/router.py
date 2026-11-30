"""Radar diário e a tela "Ofertas do dia"."""
import json
from datetime import date
from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from app.core.deps import require_user
from app.database.session import get_db
from app.models.user import User
from app.radar import service

router = APIRouter(prefix="/api/radar", tags=["radar"])


class RadarWrite(BaseModel):
    enabled: bool = False
    start_hour: int = Field(default=5, ge=0, le=23)
    niche_ids: list[int] = Field(default_factory=list, max_length=200)     # vazio = todos os nichos
    sources: list[str] = Field(default_factory=lambda: list(service.SOURCES), max_length=2)
    trust: str = Field(default="basic", pattern="^(off|basic|high)$")


@router.get("/settings")
def get_settings(db: Session = Depends(get_db), user: User = Depends(require_user)):
    row = service.settings_of(db, user.id)
    db.commit()
    return service.settings_read(db, row)


@router.put("/settings")
def save_settings(data: RadarWrite, db: Session = Depends(get_db), user: User = Depends(require_user)):
    sources = [s for s in dict.fromkeys(data.sources) if s in service.SOURCES]
    if not sources:
        raise HTTPException(422, "Escolha pelo menos uma fonte: busca por palavras ou área de ofertas.")
    row = service.settings_of(db, user.id)
    row.enabled, row.start_hour, row.trust = data.enabled, data.start_hour, data.trust
    row.niche_ids, row.sources = json.dumps(list(dict.fromkeys(data.niche_ids))), json.dumps(sources)
    db.commit()
    return service.settings_read(db, row)


class RunNow(BaseModel):
    group: str | None = Field(default=None, max_length=160)     # só os nichos deste grupo do WhatsApp


@router.post("/run")
def run_now(data: RunNow | None = None, db: Session = Depends(get_db), user: User = Depends(require_user)):
    """Roda o radar agora (mesmo que já tenha rodado hoje): as buscas entram na fila da extensão.
    Com um grupo, busca de uma vez todos os nichos ligados a ele."""
    niche_ids = None
    if data is not None and data.group:
        niche_ids = service.group_niches(db, user.id, data.group)
        if not niche_ids:
            raise HTTPException(422, f'O grupo "{data.group}" não tem nichos. Escolha os nichos dele em Grupos e nichos.')
    result = service.run(db, user, niche_ids=niche_ids)
    db.commit()
    return {**result, "settings": service.settings_read(db, service.settings_of(db, user.id))}


@router.get("/offers")
def list_offers(response: Response, day: date | None = None, group: str | None = None, db: Session = Depends(get_db),
                user: User = Depends(require_user)):
    """Ofertas do radar do dia (o mais recente, se o dia não for informado). Com grupo, só as dos nichos dele."""
    chosen = day or service.latest_day(db, user.id)
    rows = service.offers(db, user.id, chosen) if chosen else []
    if group:
        from app.models.catalog import Niche
        from sqlalchemy import select
        ids = service.group_niches(db, user.id, group)
        names = set(db.scalars(select(Niche.name).where(Niche.id.in_(ids)))) if ids else set()
        rows = [r for r in rows if names & set(r["niches"])]
    response.headers["X-Total-Count"] = str(len(rows))
    response.headers["X-Radar-Date"] = chosen.isoformat() if chosen else ""
    return rows
