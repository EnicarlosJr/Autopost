"""Radar diário: buscas por nicho sem campanha (dono e data) e configuração do radar por perfil."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "0025_radar"
down_revision = "0024_mp_help"
branch_labels = None
depends_on = None

def upgrade():
    bind = op.get_bind()
    insp = inspect(bind)
    cols = {c["name"] for c in insp.get_columns("campaign_searches")}
    with op.batch_alter_table("campaign_searches") as batch:
        if "owner_id" not in cols:
            batch.add_column(sa.Column("owner_id", sa.Integer, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=True))
        if "radar_date" not in cols:
            batch.add_column(sa.Column("radar_date", sa.Date, nullable=True))
        batch.alter_column("campaign_id", existing_type=sa.Integer, nullable=True)
    if "owner_id" not in cols:
        bind.execute(sa.text("UPDATE campaign_searches SET owner_id = (SELECT owner_id FROM campaigns "
                             "WHERE campaigns.id = campaign_searches.campaign_id) WHERE owner_id IS NULL"))
    indexes = {i["name"] for i in insp.get_indexes("campaign_searches")}
    if "ix_campaign_searches_owner_radar" not in indexes:
        op.create_index("ix_campaign_searches_owner_radar", "campaign_searches", ["owner_id", "radar_date"])
    if "radar_settings" not in set(insp.get_table_names()):
        op.create_table("radar_settings",
            sa.Column("owner_id", sa.Integer, sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
            sa.Column("enabled", sa.Boolean, nullable=False, server_default=sa.false()),
            sa.Column("start_hour", sa.Integer, nullable=False, server_default="5"),
            sa.Column("niche_ids", sa.Text, nullable=False, server_default="[]"),
            sa.Column("sources", sa.Text, nullable=False, server_default='["search", "offers"]'),
            sa.Column("trust", sa.String(10), nullable=False, server_default="basic"),
            sa.Column("last_run_date", sa.Date, nullable=True),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()))

def downgrade():
    op.drop_table("radar_settings")
    op.drop_index("ix_campaign_searches_owner_radar", table_name="campaign_searches")
    with op.batch_alter_table("campaign_searches") as batch:
        batch.drop_column("radar_date")
        batch.drop_column("owner_id")
