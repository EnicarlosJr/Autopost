"""Grupos: nichos que abastecem cada grupo (busca de todos os nichos do grupo de uma vez)."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "0029_group_niches"
down_revision = "0028_school_option_qty_auto"
branch_labels = None
depends_on = None

def upgrade():
    cols = {c["name"] for c in inspect(op.get_bind()).get_columns("group_schedules")}
    if "niche_ids" not in cols:
        with op.batch_alter_table("group_schedules") as batch:
            batch.add_column(sa.Column("niche_ids", sa.Text(), nullable=False, server_default="[]"))

def downgrade():
    with op.batch_alter_table("group_schedules") as batch:
        batch.drop_column("niche_ids")
