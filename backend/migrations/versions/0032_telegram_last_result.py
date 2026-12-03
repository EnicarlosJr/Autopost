"""Copiar ofertas: resumo da última leitura de cada canal ou grupo (para ver onde a cópia para)."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "0032_telegram_last_result"
down_revision = "0031_telegram"
branch_labels = None
depends_on = None


def upgrade():
    cols = {c["name"] for c in inspect(op.get_bind()).get_columns("telegram_sources")}
    if "last_result" not in cols:
        with op.batch_alter_table("telegram_sources") as batch:
            batch.add_column(sa.Column("last_result", sa.Text(), nullable=False, server_default=""))


def downgrade():
    with op.batch_alter_table("telegram_sources") as batch:
        batch.drop_column("last_result")
