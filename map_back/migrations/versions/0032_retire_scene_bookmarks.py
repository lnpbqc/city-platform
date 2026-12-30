"""Retire complete workspace bookmarks while retaining location bookmarks."""
from alembic import op
import sqlalchemy as sa

revision = "0032_retire_scene_bookmarks"
down_revision = "0031_building_heatmap"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("DELETE FROM bookmarks WHERE kind = 'scene'")
    with op.batch_alter_table("bookmarks") as batch:
        batch.drop_column("state")


def downgrade():
    op.add_column("bookmarks", sa.Column("state", sa.JSON(), nullable=True))
