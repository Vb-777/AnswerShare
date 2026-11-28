"""reviewer note on review items; trace id on audits

Revision ID: 0002
Revises: 0001
"""
import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("review_items", sa.Column("note", sa.Text, nullable=True))
    op.add_column("audits", sa.Column("trace_id", sa.String(32), nullable=True))


def downgrade():
    op.drop_column("audits", "trace_id")
    op.drop_column("review_items", "note")
