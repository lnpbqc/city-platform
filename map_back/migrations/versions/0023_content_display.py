"""Version-scoped content display identification."""
from alembic import op
import sqlalchemy as sa

revision = "0023_content_display"
down_revision = "0022_legacy_working_tiles"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("object_indexes", sa.Column("display_summary", sa.JSON(), nullable=True))
    op.add_column("spatial_objects", sa.Column("display_kind", sa.String(16), nullable=True))
    op.create_index("ix_spatial_objects_display_kind", "spatial_objects", ["display_kind"])


def downgrade():
    op.drop_index("ix_spatial_objects_display_kind", table_name="spatial_objects")
    op.drop_column("spatial_objects", "display_kind")
    op.drop_column("object_indexes", "display_summary")
