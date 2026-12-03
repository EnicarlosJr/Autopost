"""Telegram como fonte de ofertas: canais lidos, mensagens recebidas e a conta do usuário (canais privados)."""
from datetime import datetime, timezone
from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from app.database.session import Base


def _now():
    return datetime.now(timezone.utc)


class TelegramAccount(Base):
    """Sessão da conta do Telegram do usuário, usada só para ler canais e grupos privados.

    `session` dá acesso à conta: nunca sai do servidor e nunca é devolvida pela API."""
    __tablename__ = "telegram_accounts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True, index=True)
    phone: Mapped[str] = mapped_column(String(30), default="")
    session: Mapped[str] = mapped_column(Text, default="")
    phone_code_hash: Mapped[str] = mapped_column(String(100), default="")
    # none | code_sent | password | connected
    status: Mapped[str] = mapped_column(String(20), default="none")
    display_name: Mapped[str] = mapped_column(String(160), default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)


class TelegramSource(Base):
    """Um canal (ou grupo) do Telegram copiado para grupos do WhatsApp."""
    __tablename__ = "telegram_sources"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True)
    kind: Mapped[str] = mapped_column(String(10), default="public")       # public (t.me/s) | private (sua conta)
    channel: Mapped[str] = mapped_column(String(200))                    # @nome (público) ou "channel:ID:HASH" (privado)
    title: Mapped[str] = mapped_column(String(200), default="")
    groups: Mapped[str] = mapped_column(Text, default="[]")              # grupos do WhatsApp (JSON)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    max_per_day: Mapped[int] = mapped_column(Integer, default=20)        # por grupo
    gap_minutes: Mapped[int] = mapped_column(Integer, default=15)        # entre ofertas deste canal no mesmo grupo
    start_hour: Mapped[int] = mapped_column(Integer, default=8)
    end_hour: Mapped[int] = mapped_column(Integer, default=22)
    block_words: Mapped[str] = mapped_column(Text, default="")           # uma por linha
    last_message_id: Mapped[int] = mapped_column(BigInteger, default=0)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str] = mapped_column(Text, default="")
    last_result: Mapped[str] = mapped_column(Text, default="", server_default="")   # resumo da última leitura
    # Últimas leituras (JSON, a mais nova primeiro): [{"at": ISO, "ok": bool, "text": resumo ou erro}]
    read_log: Mapped[str] = mapped_column(Text, default="[]", server_default="[]")
    # "instant": cada oferta entra na fila assim que é lida, no ritmo do canal.
    # "daily": as ofertas do dia ficam prontas e entram nos horários livres de cada grupo (agenda do grupo),
    # a melhor primeiro, como uma campanha. O que não couber até o fim do dia é descartado.
    mode: Mapped[str] = mapped_column(String(20), default="instant", server_default="instant")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


# Estados da mensagem recebida (um registro por link de produto):
#   waiting    espera a extensão abrir o produto no seu Chrome
#   capturing  a extensão está lendo agora (reserva de 10 min)
#   queued     virou publicação nos grupos (agendada ou na fila)
#   skipped    não foi copiada (motivo em `detail`)
#   failed     a leitura falhou 3 vezes
class TelegramItem(Base):
    __tablename__ = "telegram_items"
    __table_args__ = (UniqueConstraint("source_id", "message_id", "link", name="uq_telegram_item"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("telegram_sources.id", ondelete="CASCADE"), index=True)
    message_id: Mapped[int] = mapped_column(BigInteger)
    text: Mapped[str] = mapped_column(Text, default="")
    link: Mapped[str] = mapped_column(String(2048))                      # como veio na mensagem
    product_url: Mapped[str] = mapped_column(String(2048), default="")   # página do produto, sem o afiliado de lá
    status: Mapped[str] = mapped_column(String(20), default="waiting", index=True)
    detail: Mapped[str] = mapped_column(Text, default="")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    product_id: Mapped[int | None] = mapped_column(ForeignKey("products.id", ondelete="SET NULL"), nullable=True)
    publication_ids: Mapped[str] = mapped_column(Text, default="[]")
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)
