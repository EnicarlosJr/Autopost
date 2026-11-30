"""Listas escolares: itens iguais (mesmo nome e cor) editados juntos em todas as listas."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "0030_school_item_linked"
down_revision = "0029_group_niches"
branch_labels = None
depends_on = None

def upgrade():
    cols = {c["name"] for c in inspect(op.get_bind()).get_columns("school_list_items")}
    if "linked" not in cols:
        with op.batch_alter_table("school_list_items") as batch:
            batch.add_column(sa.Column("linked", sa.Boolean(), nullable=False, server_default=sa.true()))

def downgrade():
    with op.batch_alter_table("school_list_items") as batch:
        batch.drop_column("linked")
