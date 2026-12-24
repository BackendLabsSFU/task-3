"""rename recipe title to name

Revision ID: e4c1a9b70f12
Revises: d31c8b220c99
Create Date: 2026-12-24 20:45:00.000000

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e4c1a9b70f12"
down_revision: str | Sequence[str] | None = "d31c8b220c99"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.alter_column("recipes", "title", new_column_name="name")


def downgrade() -> None:
    """Downgrade schema."""
    op.alter_column("recipes", "name", new_column_name="title")
