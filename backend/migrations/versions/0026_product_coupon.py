"""Cupom do Mercado Livre lido na página do produto ("R$ 3.199 com cupom", "10% OFF com cupom")."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "0026_product_coupon"
down_revision = "0025_radar"
branch_labels = None
depends_on = None

def upgrade():
    cols = {c["name"] for c in inspect(op.get_bind()).get_columns("products")}
    if "coupon" not in cols:
        with op.batch_alter_table("products") as batch:
            batch.add_column(sa.Column("coupon", sa.String(200), nullable=False, server_default=""))

def downgrade():
    with op.batch_alter_table("products") as batch:
        batch.drop_column("coupon")
