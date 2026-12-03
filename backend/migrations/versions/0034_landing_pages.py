"""Páginas de grupo: landing pages servidas em /grupo/<slug>/, arquivos e eventos (visitas e cliques)."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "0034_landing_pages"
down_revision = "0033_telegram_mode"
branch_labels = None
depends_on = None


def upgrade():
    tables = set(inspect(op.get_bind()).get_table_names())
    if "landing_pages" not in tables:
        op.create_table(
            "landing_pages",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("owner_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True),
            sa.Column("slug", sa.String(60), nullable=False, unique=True),
            sa.Column("title", sa.String(160), nullable=False, server_default=""),
            sa.Column("group_name", sa.String(160), nullable=False, server_default=""),
            sa.Column("invite_url", sa.String(500), nullable=False, server_default=""),
            sa.Column("pixel_id", sa.String(30), nullable=False, server_default=""),
            sa.Column("capi_token", sa.Text(), nullable=False, server_default=""),
            sa.Column("test_event_code", sa.String(40), nullable=False, server_default=""),
            sa.Column("lead_event", sa.String(40), nullable=False, server_default="Lead"),
            sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )
    if "landing_files" not in tables:
        op.create_table(
            "landing_files",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("page_id", sa.Integer(), sa.ForeignKey("landing_pages.id", ondelete="CASCADE"), nullable=False, index=True),
            sa.Column("path", sa.String(200), nullable=False),
            sa.Column("content_type", sa.String(80), nullable=False),
            sa.Column("size", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("data", sa.LargeBinary(), nullable=False),
            sa.UniqueConstraint("page_id", "path"),
        )
    if "landing_events" not in tables:
        op.create_table(
            "landing_events",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("page_id", sa.Integer(), sa.ForeignKey("landing_pages.id", ondelete="CASCADE"), nullable=False, index=True),
            sa.Column("kind", sa.String(10), nullable=False),
            sa.Column("event_id", sa.String(64), nullable=False, index=True),
            sa.Column("utm_source", sa.String(120), nullable=False, server_default=""),
            sa.Column("utm_medium", sa.String(120), nullable=False, server_default=""),
            sa.Column("utm_campaign", sa.String(160), nullable=False, server_default=""),
            sa.Column("utm_content", sa.String(160), nullable=False, server_default=""),
            sa.Column("from_meta_ad", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("meta_status", sa.String(20), nullable=False, server_default=""),
            sa.Column("meta_error", sa.String(500), nullable=False, server_default=""),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now(), index=True),
        )


def downgrade():
    op.drop_table("landing_events")
    op.drop_table("landing_files")
    op.drop_table("landing_pages")
