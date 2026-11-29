"""Listas escolares: horários fixos da conferência de preços (padrão 6h, 11h e 16h)."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "0027_school_refresh_times"
down_revision = "0026_product_coupon"
branch_labels = None
depends_on = None

def upgrade():
    cols = {c["name"] for c in inspect(op.get_bind()).get_columns("automation_rules")}
    if "school_refresh_times" not in cols:
        with op.batch_alter_table("automation_rules") as batch:
            batch.add_column(sa.Column("school_refresh_times", sa.String(60), nullable=False, server_default="6,11,16"))

def downgrade():
    with op.batch_alter_table("automation_rules") as batch:
        batch.drop_column("school_refresh_times")
