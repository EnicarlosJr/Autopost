"""Listas escolares no automático: opções escolhidas pela busca (auto) e a chave geral do piloto."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "0035_school_autopilot"
down_revision = "0034_landing_pages"
branch_labels = None
depends_on = None

def upgrade():
    insp = inspect(op.get_bind())
    cols = {c["name"] for c in insp.get_columns("school_list_options")}
    if "auto" not in cols:
        with op.batch_alter_table("school_list_options") as batch:
            # As opções que já existem foram escolhidas por você: ficam fixadas (auto = falso).
            batch.add_column(sa.Column("auto", sa.Boolean(), nullable=False, server_default=sa.false()))
    cols = {c["name"] for c in insp.get_columns("automation_rules")}
    if "school_autopilot" not in cols:
        with op.batch_alter_table("automation_rules") as batch:
            batch.add_column(sa.Column("school_autopilot", sa.Boolean(), nullable=False, server_default=sa.true()))

def downgrade():
    with op.batch_alter_table("school_list_options") as batch:
        batch.drop_column("auto")
    with op.batch_alter_table("automation_rules") as batch:
        batch.drop_column("school_autopilot")
