"""Telegram como fonte: canais copiados para o WhatsApp, mensagens recebidas e conta para canais privados."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "0031_telegram"
down_revision = "0030_school_item_linked"
branch_labels = None
depends_on = None


def upgrade():
    tables = set(inspect(op.get_bind()).get_table_names())
    if "telegram_accounts" not in tables:
        op.create_table("telegram_accounts",
                        sa.Column("id", sa.Integer(), primary_key=True),
                        sa.Column("owner_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
                        sa.Column("phone", sa.String(30), nullable=False, server_default=""),
                        sa.Column("session", sa.Text(), nullable=False, server_default=""),
                        sa.Column("phone_code_hash", sa.String(100), nullable=False, server_default=""),
                        sa.Column("status", sa.String(20), nullable=False, server_default="none"),
                        sa.Column("display_name", sa.String(160), nullable=False, server_default=""),
                        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True))
        op.create_index("ix_telegram_accounts_owner_id", "telegram_accounts", ["owner_id"], unique=True)
    if "telegram_sources" not in tables:
        op.create_table("telegram_sources",
                        sa.Column("id", sa.Integer(), primary_key=True),
                        sa.Column("owner_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=True),
                        sa.Column("kind", sa.String(10), nullable=False, server_default="public"),
                        sa.Column("channel", sa.String(200), nullable=False),
                        sa.Column("title", sa.String(200), nullable=False, server_default=""),
                        sa.Column("groups", sa.Text(), nullable=False, server_default="[]"),
                        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
                        sa.Column("max_per_day", sa.Integer(), nullable=False, server_default="20"),
                        sa.Column("gap_minutes", sa.Integer(), nullable=False, server_default="15"),
                        sa.Column("start_hour", sa.Integer(), nullable=False, server_default="8"),
                        sa.Column("end_hour", sa.Integer(), nullable=False, server_default="22"),
                        sa.Column("block_words", sa.Text(), nullable=False, server_default=""),
                        sa.Column("last_message_id", sa.BigInteger(), nullable=False, server_default="0"),
                        sa.Column("last_checked_at", sa.DateTime(timezone=True), nullable=True),
                        sa.Column("last_error", sa.Text(), nullable=False, server_default=""),
                        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True))
        op.create_index("ix_telegram_sources_owner_id", "telegram_sources", ["owner_id"])
    if "telegram_items" not in tables:
        op.create_table("telegram_items",
                        sa.Column("id", sa.Integer(), primary_key=True),
                        sa.Column("source_id", sa.Integer(), sa.ForeignKey("telegram_sources.id", ondelete="CASCADE"), nullable=False),
                        sa.Column("message_id", sa.BigInteger(), nullable=False),
                        sa.Column("text", sa.Text(), nullable=False, server_default=""),
                        sa.Column("link", sa.String(2048), nullable=False),
                        sa.Column("product_url", sa.String(2048), nullable=False, server_default=""),
                        sa.Column("status", sa.String(20), nullable=False, server_default="waiting"),
                        sa.Column("detail", sa.Text(), nullable=False, server_default=""),
                        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
                        sa.Column("product_id", sa.Integer(), sa.ForeignKey("products.id", ondelete="SET NULL"), nullable=True),
                        sa.Column("publication_ids", sa.Text(), nullable=False, server_default="[]"),
                        sa.Column("posted_at", sa.DateTime(timezone=True), nullable=True),
                        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
                        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
                        sa.UniqueConstraint("source_id", "message_id", "link", name="uq_telegram_item"))
        op.create_index("ix_telegram_items_source_id", "telegram_items", ["source_id"])
        op.create_index("ix_telegram_items_status", "telegram_items", ["status"])
        op.create_index("ix_telegram_items_created_at", "telegram_items", ["created_at"])


def downgrade():
    op.drop_table("telegram_items")
    op.drop_table("telegram_sources")
    op.drop_table("telegram_accounts")
