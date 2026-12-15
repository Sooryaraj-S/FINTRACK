"""Add SNS workflow events and invoices for overdue reminders."""
from uuid import uuid4

from alembic import op
import sqlalchemy as sa

revision = "0002_sns_workbench"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def _create_integration_events() -> None:
    op.create_table(
        "integration_events",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("business_id", sa.Integer(), sa.ForeignKey("businesses.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("workflow_name", sa.String(length=80), nullable=False),
        sa.Column("event_type", sa.String(length=100), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="pending"),
        sa.Column("execution_reference", sa.String(length=255), nullable=True),
        sa.Column("result_summary", sa.Text(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("idempotency_key", sa.String(length=255), nullable=False),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("idempotency_key", name="uq_integration_events_idempotency_key"),
    )
    op.create_index("ix_integration_events_business_id", "integration_events", ["business_id"])
    op.create_index("ix_integration_events_event_type", "integration_events", ["event_type"])
    op.create_index("ix_integration_events_status", "integration_events", ["status"])
    op.create_index(
        "ix_integration_events_business_created", "integration_events", ["business_id", "created_at"]
    )


def _create_invoices() -> None:
    op.create_table(
        "invoices",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("business_id", sa.Integer(), sa.ForeignKey("businesses.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("customer_id", sa.Integer(), sa.ForeignKey("customers.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("amount_due", sa.Numeric(12, 2), nullable=False),
        sa.Column("due_date", sa.Date(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_invoices_business_id", "invoices", ["business_id"])
    op.create_index("ix_invoices_customer_id", "invoices", ["customer_id"])
    op.create_index("ix_invoices_business_due_date", "invoices", ["business_id", "due_date"])


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "integration_events" in inspector.get_table_names():
        existing_columns = {column["name"] for column in inspector.get_columns("integration_events")}
        if "idempotency_key" not in existing_columns:
            legacy = sa.Table(
                "integration_events", sa.MetaData(), autoload_with=bind
            )
            legacy_rows = list(bind.execute(sa.select(legacy)).mappings())
            for index in inspector.get_indexes("integration_events"):
                op.drop_index(index["name"], table_name="integration_events")
            op.rename_table("integration_events", "legacy_integration_events")
            _create_integration_events()
            events = sa.Table("integration_events", sa.MetaData(), autoload_with=bind)
            for row in legacy_rows:
                status_value = row["status"] if row["status"] in {
                    "pending", "triggered", "completed", "failed"
                } else "failed"
                bind.execute(events.insert().values(
                    id=uuid4(),
                    business_id=row["business_id"],
                    workflow_name="manual",
                    event_type=row["event_type"],
                    payload=row["payload"] or {},
                    status=status_value,
                    execution_reference=None,
                    result_summary="Migrated from the legacy integration event log",
                    error_message=None,
                    idempotency_key=f"legacy:{row['id']}",
                    attempt_count=0,
                    created_at=row["created_at"],
                    completed_at=row.get("processed_at"),
                ))
            op.drop_table("legacy_integration_events")
    else:
        _create_integration_events()

    if "invoices" not in sa.inspect(bind).get_table_names():
        _create_invoices()


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "invoices" in inspector.get_table_names() and bind.execute(
        sa.text("SELECT COUNT(*) FROM invoices")
    ).scalar_one():
        raise RuntimeError("Cannot downgrade while invoice records exist.")
    if "invoices" in inspector.get_table_names():
        op.drop_table("invoices")

    if "integration_events" not in inspector.get_table_names():
        return
    events = sa.Table("integration_events", sa.MetaData(), autoload_with=bind)
    event_rows = list(bind.execute(sa.select(events).order_by(events.c.created_at)).mappings())
    for index in inspector.get_indexes("integration_events"):
        op.drop_index(index["name"], table_name="integration_events")
    op.rename_table("integration_events", "sns_integration_events_new")
    op.create_table(
        "integration_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("business_id", sa.Integer(), sa.ForeignKey("businesses.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("event_type", sa.String(length=100), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
    )
    legacy_events = sa.Table("integration_events", sa.MetaData(), autoload_with=bind)
    assigned_ids: set[int] = set()
    next_id = 1
    for row in event_rows:
        key = row["idempotency_key"]
        try:
            migrated_id = int(key.removeprefix("legacy:")) if key.startswith("legacy:") else next_id
        except ValueError:
            migrated_id = next_id
        while migrated_id in assigned_ids:
            migrated_id = next_id
        assigned_ids.add(migrated_id)
        next_id = max(next_id, migrated_id + 1)
        bind.execute(legacy_events.insert().values(
            id=migrated_id,
            business_id=row["business_id"],
            event_type=row["event_type"],
            payload=row["payload"],
            status=row["status"],
            created_at=row["created_at"],
            processed_at=row["completed_at"],
        ))
    op.drop_table("sns_integration_events_new")
