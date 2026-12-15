"""Create the initial AI FinTrack schema."""
from alembic import op
import sqlalchemy as sa

from app import models
from app.database import Base

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    Base.metadata.create_all(bind=op.get_bind())
    categories = sa.table("business_categories", sa.column("name", sa.String))
    op.bulk_insert(categories, [{"name": name} for name in
        ("Retail", "Food & beverage", "Services", "Wholesale", "Salon", "Repair shop", "Other")])


def downgrade():
    Base.metadata.drop_all(bind=op.get_bind())
