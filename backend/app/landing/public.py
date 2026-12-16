"""Páginas de grupo abertas ao público (sem login): /grupo/<slug>/ e os arquivos dela.

Cada visita e cada clique em "Entrar no grupo" ficam registrados (sem IP, nome ou telefone) e, com o token
da API de Conversões, vão para a Meta pelo servidor, com o mesmo event_id do Pixel (a Meta conta uma vez só)."""
import logging
import os
from datetime import timedelta
import requests
from fastapi import APIRouter, BackgroundTasks, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.database import session as db_session
from app.database.session import get_db
from app.landing import service
from app.models.landing import LandingEvent, LandingFile, LandingPage

log = logging.getLogger(__name__)
router = APIRouter(prefix="/grupo", tags=["landing-public"])
NOT_FOUND = ("<!doctype html><html lang='pt-BR'><meta charset='utf-8'><meta name='viewport' content='width=device-width, initial-scale=1'>"
             "<title>Página não encontrada</title><body style='font-family:system-ui;padding:40px'>"
             "<h1>Página não encontrada</h1><p>Confira o link.</p></body></html>")
UTM = ("utm_source", "utm_medium", "utm_campaign", "utm_content")


def graph_url(pixel_id: str) -> str:
    version = os.getenv("META_GRAPH_VERSION", "v21.0").strip() or "v21.0"
    return f"https://graph.facebook.com/{version}/{pixel_id}/events"


def post_to_meta(pixel_id: str, token: str, event: dict, test_code: str = "") -> str:
    """Envia um evento pela API de Conversões. Devolve "" se deu certo ou o motivo do erro."""
    body = {"data": [event]}
    if test_code:
        body["test_event_code"] = test_code
    try:
        r = requests.post(graph_url(pixel_id), params={"access_token": token}, json=body, timeout=10)
    except requests.RequestException as exc:
        return f"Sem conexão com a Meta: {str(exc)[:200]}"
    if r.status_code == 200:
        return ""
    try:
        message = r.json().get("error", {}).get("message", "")
    except ValueError:
        message = r.text[:200]
    return f"Meta respondeu {r.status_code}: {message}"[:500]


def _deliver(event_row_id: int, pixel_id: str, token: str, event: dict, test_code: str) -> None:
    error = post_to_meta(pixel_id, token, event, test_code)
    with db_session.SessionLocal() as db:
        row = db.get(LandingEvent, event_row_id)
        if row is not None:
            row.meta_status, row.meta_error = ("error", error) if error else ("sent", "")
            db.commit()
    if error:
        log.warning("API de Conversões: %s", error)


def _page(db: Session, slug: str) -> LandingPage | None:
    page = db.scalar(select(LandingPage).where(LandingPage.slug == slug))
    return page if page is not None and page.active else None


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else ""


def _record(db: Session, page: LandingPage, request: Request, kind: str, event_id: str, tasks: BackgroundTasks,
            event_name: str) -> LandingEvent:
    q = request.query_params
    row = LandingEvent(page_id=page.id, kind=kind, event_id=event_id, from_meta_ad=bool(q.get("fbclid")),
                       **{k: service.clean_utm(q.get(k), 120 if k in ("utm_source", "utm_medium") else 160) for k in UTM})
    db.add(row)
    db.flush()
    if page.pixel_id and page.capi_token:
        url = str(request.url.replace(query=""))
        if kind == "click":
            url = url.removesuffix("/entrar") + "/"
        event = service.meta_event(event_name, event_id, url, _client_ip(request), request.headers.get("user-agent", ""),
                                   fbp=request.cookies.get("_fbp", ""),
                                   fbc=service.fbc_from(q.get("fbclid", ""), request.cookies.get("_fbc", "")),
                                   content_name=page.group_name or page.title)
        tasks.add_task(_deliver, row.id, page.pixel_id, page.capi_token, event, page.test_event_code)
    return row


@router.get("/{slug}", include_in_schema=False)
def without_slash(slug: str, request: Request):
    """Os arquivos da página são relativos (logo.png): o endereço precisa terminar em "/"."""
    query = f"?{request.url.query}" if request.url.query else ""
    return RedirectResponse(f"/grupo/{slug}/{query}", status_code=308)


@router.get("/{slug}/", response_class=HTMLResponse)
def page_view(slug: str, request: Request, tasks: BackgroundTasks, db: Session = Depends(get_db)):
    page = _page(db, slug)
    index = db.scalar(select(LandingFile).where(LandingFile.page_id == page.id, LandingFile.path == "index.html")) if page else None
    if index is None:
        return HTMLResponse(NOT_FOUND, status_code=404)
    view_id = service.new_event_id("view")
    _record(db, page, request, "view", view_id, tasks, "PageView")
    db.commit()
    body = service.render(index.data.decode("utf-8", "replace"), slug=page.slug, pixel_id=page.pixel_id, view_id=view_id,
                          lead_event=page.lead_event or "Lead", group=page.group_name or page.title)
    return HTMLResponse(body, headers={"Cache-Control": "no-store"})


@router.get("/{slug}/entrar")
def join(slug: str, request: Request, tasks: BackgroundTasks, eid: str = "", db: Session = Depends(get_db)):
    """Clique em "Entrar no grupo": registra, avisa a Meta (API de Conversões) e abre o convite do grupo."""
    page = _page(db, slug)
    if page is None or not service.valid_invite(page.invite_url):
        return HTMLResponse(NOT_FOUND, status_code=404)
    event_id = service.clean_event_id(eid, "click")
    seen = db.scalar(select(LandingEvent.id).where(LandingEvent.page_id == page.id, LandingEvent.event_id == event_id,
                                                   LandingEvent.kind == "click"))
    if seen is None:   # voltar e tocar de novo com o mesmo id não conta duas vezes
        _record(db, page, request, "click", event_id, tasks, page.lead_event or "Lead")
        db.commit()
    return RedirectResponse(page.invite_url, status_code=302, headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})


@router.get("/{slug}/{path:path}")
def page_file(slug: str, path: str, request: Request, db: Session = Depends(get_db)):
    page = _page(db, slug)
    row = db.scalar(select(LandingFile).where(LandingFile.page_id == page.id, LandingFile.path == path)) if page else None
    if row is None or path == "index.html":
        if page is not None and path == "index.html":
            return RedirectResponse(f"/grupo/{slug}/", status_code=308)
        return Response("Arquivo não encontrado", status_code=404, media_type="text/plain; charset=utf-8")
    headers = {"Accept-Ranges": "bytes", "Cache-Control": "public, max-age=3600"}
    try:
        span = service.byte_range(request.headers.get("range"), row.size or len(row.data))
    except ValueError:
        return Response(status_code=416, headers={"Content-Range": f"bytes */{len(row.data)}"})
    if span is None:
        return Response(row.data, media_type=row.content_type, headers=headers)
    start, end = span
    headers["Content-Range"] = f"bytes {start}-{end}/{len(row.data)}"
    return Response(row.data[start:end + 1], status_code=206, media_type=row.content_type, headers=headers)


def stats(db: Session, page_id: int, days: int, zone) -> dict:
    """Visitas e cliques por dia e por origem (UTM), e os últimos erros da API de Conversões."""
    from app.publications.service import now
    since = now() - timedelta(days=days)
    rows = list(db.scalars(select(LandingEvent).where(LandingEvent.page_id == page_id, LandingEvent.created_at >= since)
                           .order_by(LandingEvent.created_at)))
    by_day: dict[str, dict] = {}
    by_source: dict[tuple, dict] = {}
    totals = {"view": 0, "click": 0, "meta_ad_click": 0, "meta_sent": 0, "meta_error": 0}
    for r in rows:
        created = r.created_at if r.created_at.tzinfo else r.created_at.replace(tzinfo=__import__("datetime").timezone.utc)
        day = created.astimezone(zone).date().isoformat()
        by_day.setdefault(day, {"day": day, "view": 0, "click": 0})[r.kind] += 1
        key = (r.utm_source or ("meta (anúncio)" if r.from_meta_ad else "direto"), r.utm_campaign)
        by_source.setdefault(key, {"source": key[0], "campaign": key[1], "view": 0, "click": 0})[r.kind] += 1
        totals[r.kind] += 1
        if r.kind == "click" and r.from_meta_ad:
            totals["meta_ad_click"] += 1
        if r.meta_status == "sent":
            totals["meta_sent"] += 1
        elif r.meta_status == "error":
            totals["meta_error"] += 1
    errors = [r.meta_error for r in reversed(rows) if r.meta_status == "error"][:3]
    sources = sorted(by_source.values(), key=lambda s: (-s["click"], -s["view"]))[:20]
    return {"days": days, "totals": totals, "by_day": sorted(by_day.values(), key=lambda d: d["day"]),
            "by_source": sources, "meta_errors": errors}
