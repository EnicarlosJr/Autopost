"""Copiar ofertas: modo de envio do canal ("instant" = na hora, "daily" = junta as do dia e distribui como campanha)."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "0033_telegram_mode"
down_revision = "0032_telegram_last_result"
branch_labels = None
depends_on = None


def upgrade():
    cols = {c["name"] for c in inspect(op.get_bind()).get_columns("telegram_sources")}
    if "mode" not in cols:
        with op.batch_alter_table("telegram_sources") as batch:
            batch.add_column(sa.Column("mode", sa.String(20), nullable=False, server_default="instant"))


def downgrade():
    with op.batch_alter_table("telegram_sources") as batch:
        batch.drop_column("mode")
