"""Listas escolares: quantidade a comprar calculada pelo pedido da escola e pela embalagem do anúncio.

Opções com quantidade diferente de 1 foram digitadas por você e continuam manuais.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "0028_school_option_qty_auto"
down_revision = "0027_school_refresh_times"
branch_labels = None
depends_on = None

def upgrade():
    cols = {c["name"] for c in inspect(op.get_bind()).get_columns("school_list_options")}
    if "qty_auto" not in cols:
        with op.batch_alter_table("school_list_options") as batch:
            batch.add_column(sa.Column("qty_auto", sa.Boolean(), nullable=False, server_default=sa.true()))
        op.execute("UPDATE school_list_options SET qty_auto = false WHERE buy_qty <> 1")

def downgrade():
    with op.batch_alter_table("school_list_options") as batch:
        batch.drop_column("qty_auto")
