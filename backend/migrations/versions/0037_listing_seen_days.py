"""Acervo com memória: em quantos dias diferentes cada anúncio apareceu nas buscas (novidade x cansaço)."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "0037_listing_seen_days"
down_revision = "0036_telegram_read_log"
branch_labels = None
depends_on = None


def upgrade():
    cols = {c["name"] for c in inspect(op.get_bind()).get_columns("listings")}
    with op.batch_alter_table("listings") as batch:
        if "seen_days" not in cols:
            batch.add_column(sa.Column("seen_days", sa.Integer(), nullable=False, server_default="0"))
        if "seen_on" not in cols:
            batch.add_column(sa.Column("seen_on", sa.Date(), nullable=True))


def downgrade():
    with op.batch_alter_table("listings") as batch:
        batch.drop_column("seen_on")
        batch.drop_column("seen_days")
