"""Páginas de grupo (landing pages): a página de cada grupo do WhatsApp, servida pelo Autopost em /grupo/<slug>/,
com o Pixel e a API de Conversões da Meta medindo visitas e cliques em "Entrar no grupo"."""
from datetime import datetime, timezone
from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, LargeBinary, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from app.database.session import Base


def _now():
    return datetime.now(timezone.utc)


class LandingPage(Base):
    __tablename__ = "landing_pages"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    slug: Mapped[str] = mapped_column(String(60), unique=True)
    title: Mapped[str] = mapped_column(String(160), default="")
    group_name: Mapped[str] = mapped_column(String(160), default="")        # grupo do WhatsApp da página
    invite_url: Mapped[str] = mapped_column(String(500), default="")       # convite do grupo (chat.whatsapp.com/...)
    pixel_id: Mapped[str] = mapped_column(String(30), default="")
    # Token da API de Conversões (Gerenciador de Eventos > Configurações). Fica no servidor e nunca volta pela API.
    capi_token: Mapped[str] = mapped_column(Text, default="")
    test_event_code: Mapped[str] = mapped_column(String(40), default="")   # "TEST123": eventos aparecem em Testar eventos
    lead_event: Mapped[str] = mapped_column(String(40), default="Lead")    # evento do clique em "Entrar no grupo"
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)


class LandingFile(Base):
    """Arquivos da página (index.html, imagens, vídeo), guardados no banco: entram no backup e sobrevivem ao deploy."""
    __tablename__ = "landing_files"
    __table_args__ = (UniqueConstraint("page_id", "path"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    page_id: Mapped[int] = mapped_column(ForeignKey("landing_pages.id", ondelete="CASCADE"), index=True)
    path: Mapped[str] = mapped_column(String(200))
    content_type: Mapped[str] = mapped_column(String(80))
    size: Mapped[int] = mapped_column(Integer, default=0)
    data: Mapped[bytes] = mapped_column(LargeBinary)


class LandingEvent(Base):
    """Uma visita ("view") ou um clique em entrar no grupo ("click"). Sem IP, telefone ou nome (LGPD):
    só a origem da campanha (UTM) e se veio de anúncio da Meta."""
    __tablename__ = "landing_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    page_id: Mapped[int] = mapped_column(ForeignKey("landing_pages.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(10))
    event_id: Mapped[str] = mapped_column(String(64), index=True)
    utm_source: Mapped[str] = mapped_column(String(120), default="")
    utm_medium: Mapped[str] = mapped_column(String(120), default="")
    utm_campaign: Mapped[str] = mapped_column(String(160), default="")
    utm_content: Mapped[str] = mapped_column(String(160), default="")
    from_meta_ad: Mapped[bool] = mapped_column(Boolean, default=False)       # tinha fbclid
    meta_status: Mapped[str] = mapped_column(String(20), default="")         # "" (sem token) | sent | error
    meta_error: Mapped[str] = mapped_column(String(500), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)
