"""Track the display rules used by an object index."""
from alembic import op
import sqlalchemy as sa

revision = "0024_display_rule_version"
down_revision = "0023_content_display"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("object_indexes", sa.Column("display_rule_version", sa.Integer(), nullable=True))


def downgrade():
    op.drop_column("object_indexes", "display_rule_version")
