"""Copiar ofertas: histórico das últimas leituras de cada canal ou grupo (confirmação de que a leitura rodou)."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "0036_telegram_read_log"
down_revision = "0035_school_autopilot"
branch_labels = None
depends_on = None


def upgrade():
    cols = {c["name"] for c in inspect(op.get_bind()).get_columns("telegram_sources")}
    if "read_log" not in cols:
        with op.batch_alter_table("telegram_sources") as batch:
            batch.add_column(sa.Column("read_log", sa.Text(), nullable=False, server_default="[]"))


def downgrade():
    with op.batch_alter_table("telegram_sources") as batch:
        batch.drop_column("read_log")
