"""Páginas de grupo: .zip do site, página com Pixel e rastreio, clique registrado e enviado pela API de Conversões."""
import io
import zipfile
import pytest
from app.landing import public, service
from app.models.landing import LandingEvent
from tests.test_publication_flow import env  # noqa: F401  (fixture)

INDEX = """<!DOCTYPE html><html><head><meta charset="utf-8"><title>BASE92 Casa</title></head><body>
<a class="cta js-link" href="https://chat.whatsapp.com/JK4WjagExC66klSR2cyeNj">Entrar no grupo grátis</a>
<video src="reel.mp4"></video><script>const LINK='https://chat.whatsapp.com/JK4WjagExC66klSR2cyeNj';</script></body></html>"""


def _zip(files: dict[str, bytes], folder: str = "") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in files.items():
            z.writestr(folder + name, data)
    return buf.getvalue()


def test_read_zip_strips_outer_folder_and_validates():
    files = service.read_zip(_zip({"index.html": INDEX.encode(), "logo.png": b"png", "__MACOSX/x": b""}, "BASE92_Casa_site/"))
    assert sorted(f.path for f in files) == ["index.html", "logo.png"]
    assert next(f for f in files if f.path == "logo.png").content_type == "image/png"
    with pytest.raises(service.PageError, match="index.html"):
        service.read_zip(_zip({"logo.png": b"x"}))
    with pytest.raises(service.PageError, match="Tipo de arquivo"):
        service.read_zip(_zip({"index.html": b"x", "run.php": b"x"}))
    with pytest.raises(service.PageError, match="zip"):
        service.read_zip(b"nao e zip")
    assert service.invite_in(INDEX) == "https://chat.whatsapp.com/JK4WjagExC66klSR2cyeNj"
    assert service.title_in(INDEX) == "BASE92 Casa"
    assert service.byte_range("bytes=0-1", 10) == (0, 1) and service.byte_range("bytes=5-", 10) == (5, 9)
    assert service.byte_range("bytes=-3", 10) == (7, 9) and service.byte_range(None, 10) is None
    with pytest.raises(ValueError):
        service.byte_range("bytes=20-", 10)


def test_render_injects_pixel_and_tracker_after_page_scripts():
    out = service.render(INDEX, slug="casa", pixel_id="123456789012345", view_id="v1", lead_event="Lead", group="Casa")
    head, body = out.split("</head>", 1)
    assert "fbq('init',\"123456789012345\")" in head and 'eventID:"v1"' in head
    assert body.index("const LINK") < body.index('"/grupo/casa/entrar"')     # o rastreio roda depois do script da página
    assert "fbq" not in service.render(INDEX, slug="casa", pixel_id="", view_id="v", lead_event="Lead", group="")[:200]


def test_page_view_click_and_conversions_api(env, monkeypatch):
    client, Session = env
    sent = []
    monkeypatch.setattr(public.db_session, "SessionLocal", Session)
    monkeypatch.setattr(public.requests, "post", lambda url, params, json, timeout: (sent.append((url, params, json)),
                                                                                    type("R", (), {"status_code": 200})())[1])
    r = client.post("/api/landing-pages", json={"slug": "Casa", "group_name": "BASE92 Casa", "pixel_id": "123456789012345",
                                                "capi_token": "SEGREDO", "test_event_code": "TEST1"})
    assert r.status_code == 201, r.text
    page = r.json()
    assert page["slug"] == "casa" and page["has_capi_token"] and "capi_token" not in page and page["url"].endswith("/grupo/casa/")
    assert client.get("/grupo/casa/").status_code == 404                          # sem arquivos ainda
    up = client.post(f"/api/landing-pages/{page['id']}/files",
                     files={"file": ("site.zip", _zip({"index.html": INDEX.encode(), "reel.mp4": b"0123456789"}), "application/zip")})
    assert up.status_code == 200, up.text
    assert up.json()["invite_url"] == "https://chat.whatsapp.com/JK4WjagExC66klSR2cyeNj" and up.json()["title"] == "BASE92 Casa"

    public_client = client.__class__(client.app)                                  # visitante, sem login
    assert public_client.get("/grupo/casa", follow_redirects=False).headers["location"] == "/grupo/casa/"
    view = public_client.get("/grupo/casa/?utm_source=instagram&utm_campaign=reels&fbclid=ABC",
                             headers={"user-agent": "Mozilla/5.0 Teste"})
    assert view.status_code == 200 and "fbq('init'" in view.text and "/grupo/casa/entrar" in view.text
    video = public_client.get("/grupo/casa/reel.mp4", headers={"range": "bytes=2-5"})
    assert video.status_code == 206 and video.content == b"2345" and video.headers["content-range"] == "bytes 2-5/10"

    public_client.cookies.set("_fbp", "fb.1.1.99")
    click = public_client.get("/grupo/casa/entrar?eid=cabc123456&utm_source=instagram&utm_campaign=reels&fbclid=ABC",
                              headers={"user-agent": "Mozilla/5.0 Teste"}, follow_redirects=False)
    assert click.status_code == 302 and click.headers["location"] == "https://chat.whatsapp.com/JK4WjagExC66klSR2cyeNj"
    public_client.get("/grupo/casa/entrar?eid=cabc123456", follow_redirects=False)      # mesmo clique de novo: não conta 2x

    lead = [body for _, _, body in sent if body["data"][0]["event_name"] == "Lead"]
    assert len(lead) == 1 and lead[0]["test_event_code"] == "TEST1"
    event = lead[0]["data"][0]
    assert event["event_id"] == "cabc123456" and event["action_source"] == "website"
    assert event["user_data"]["fbp"] == "fb.1.1.99" and event["user_data"]["fbc"].endswith(".ABC")
    assert event["event_source_url"].endswith("/grupo/casa/") and sent[0][1] == {"access_token": "SEGREDO"}
    assert {b["data"][0]["event_name"] for _, _, b in sent} == {"PageView", "Lead"}

    with Session() as db:
        rows = db.query(LandingEvent).all()
        assert sorted(r.kind for r in rows) == ["click", "view"] and all(r.meta_status == "sent" for r in rows)
        assert all(r.utm_source == "instagram" and r.from_meta_ad for r in rows)
    stats = client.get(f"/api/landing-pages/{page['id']}/stats").json()
    assert stats["totals"]["view"] == 1 and stats["totals"]["click"] == 1 and stats["totals"]["meta_ad_click"] == 1
    assert stats["by_source"][0] == {"source": "instagram", "campaign": "reels", "view": 1, "click": 1}

    # Página pausada some do ar; token vazio no PUT mantém o salvo.
    body = {"slug": "casa", "group_name": "BASE92 Casa", "pixel_id": "123456789012345", "active": False}
    assert client.put(f"/api/landing-pages/{page['id']}", json=body).json()["has_capi_token"]
    assert public_client.get("/grupo/casa/").status_code == 404


def test_clean_utm_decodes_and_drops_empty_macros():
    assert service.clean_utm("%5BB92%5D+LEAD+-+Grupo+Casa+-+Dez26") == "[B92] LEAD - Grupo Casa - Dez26"
    assert service.clean_utm("%255BB92%255D+LEAD") == "[B92] LEAD"           # codificado duas vezes
    assert service.clean_utm("[B92] LEAD - Grupo Casa - Dez26") == "[B92] LEAD - Grupo Casa - Dez26"
    assert service.clean_utm("{{campaign.name}}") == "" and service.clean_utm(None) == ""
    assert service.clean_utm("x" * 300, 120) == "x" * 120


def test_page_validation(env):
    client, _ = env
    assert client.post("/api/landing-pages", json={"slug": "x"}).status_code == 422
    assert client.post("/api/landing-pages", json={"slug": "casa", "invite_url": "https://golpe.example/x"}).status_code == 422
    assert client.post("/api/landing-pages", json={"slug": "casa", "pixel_id": "abc"}).status_code == 422
    assert client.post("/api/landing-pages", json={"slug": "casa"}).status_code == 201
    assert client.post("/api/landing-pages", json={"slug": "casa"}).status_code == 409
