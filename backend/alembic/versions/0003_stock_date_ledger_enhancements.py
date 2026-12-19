"""stock update date, ledger previous balance, unit cost, value, source id and adjustment idempotency

Revision ID: 0003
Revises: 0002
"""
from alembic import op
import sqlalchemy as sa

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("inventory_movements") as batch:
        batch.add_column(sa.Column("previous_balance", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("unit_cost", sa.Numeric(12, 2), nullable=True))
        batch.add_column(sa.Column("total_value", sa.Numeric(12, 2), nullable=True))
        batch.add_column(sa.Column("transaction_date", sa.Date(), nullable=True))
        batch.add_column(sa.Column("source_id", sa.String(length=64), nullable=True))
        batch.create_index("ix_inventory_movements_transaction_date", ["transaction_date"], unique=False)
        batch.create_index("ix_inventory_movements_med_txn_date", ["medicine_id", "transaction_date"], unique=False)

    with op.batch_alter_table("adjustment_requests") as batch:
        batch.add_column(sa.Column("request_id", sa.Uuid(), nullable=True))
        batch.add_column(sa.Column("unit_cost", sa.Numeric(12, 2), nullable=True))
        batch.add_column(sa.Column("stock_update_date", sa.Date(), nullable=True))
        batch.create_unique_constraint("uq_adjustment_requests_request_id", ["request_id"])
        batch.create_index("ix_adjustment_requests_stock_update_date", ["stock_update_date"], unique=False)

    # Backfill existing records so historical data remains intact and consistent.
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        bind.execute(sa.text("""
            UPDATE inventory_movements
            SET previous_balance = balance_after - qty_change,
                transaction_date = (created_at AT TIME ZONE 'Asia/Kolkata')::date
            WHERE previous_balance IS NULL OR transaction_date IS NULL
        """))
        bind.execute(sa.text("""
            UPDATE adjustment_requests
            SET stock_update_date = (requested_at AT TIME ZONE 'Asia/Kolkata')::date
            WHERE stock_update_date IS NULL
        """))
    else:
        bind.execute(sa.text("""
            UPDATE inventory_movements
            SET previous_balance = balance_after - qty_change,
                transaction_date = DATE(created_at)
            WHERE previous_balance IS NULL OR transaction_date IS NULL
        """))
        bind.execute(sa.text("""
            UPDATE adjustment_requests
            SET stock_update_date = DATE(requested_at)
            WHERE stock_update_date IS NULL
        """))


def downgrade() -> None:
    with op.batch_alter_table("adjustment_requests") as batch:
        batch.drop_index("ix_adjustment_requests_stock_update_date")
        batch.drop_constraint("uq_adjustment_requests_request_id", type_="unique")
        batch.drop_column("stock_update_date")
        batch.drop_column("unit_cost")
        batch.drop_column("request_id")

    with op.batch_alter_table("inventory_movements") as batch:
        batch.drop_index("ix_inventory_movements_med_txn_date")
        batch.drop_index("ix_inventory_movements_transaction_date")
        batch.drop_column("source_id")
        batch.drop_column("transaction_date")
        batch.drop_column("total_value")
        batch.drop_column("unit_cost")
        batch.drop_column("previous_balance")
