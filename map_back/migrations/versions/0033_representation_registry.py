"""Register standardized model and dataset packages for urban representation."""

from alembic import op
import sqlalchemy as sa


revision = "0033_representation_registry"
down_revision = "0032_retire_scene_bookmarks"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "representation_model_packages",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("model_id", sa.String(80), nullable=False),
        sa.Column("version", sa.String(32), nullable=False),
        sa.Column("display_name", sa.String(80), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("schema_version", sa.String(16), nullable=False),
        sa.Column("package_format", sa.String(40), nullable=False),
        sa.Column("input_schema", sa.String(80), nullable=False),
        sa.Column("runtime_type", sa.String(40), nullable=False),
        sa.Column("runtime_adapter", sa.String(80), nullable=True),
        sa.Column("archive_sha256", sa.String(64), nullable=False, unique=True),
        sa.Column("manifest_sha256", sa.String(64), nullable=False),
        sa.Column("source_filename", sa.String(255), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("storage_path", sa.String(255), nullable=False),
        sa.Column("manifest", sa.JSON(), nullable=False),
        sa.Column("capabilities", sa.JSON(), nullable=False),
        sa.Column("validation", sa.JSON(), nullable=False),
        sa.Column("validated_at", sa.DateTime(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.UniqueConstraint("model_id", "version", name="uq_representation_model_packages_version"),
    )
    op.create_index("ix_representation_model_packages_model_id", "representation_model_packages", ["model_id"])
    op.create_table(
        "representation_data_packages",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("dataset_id", sa.String(80), nullable=False),
        sa.Column("version", sa.String(32), nullable=False),
        sa.Column("display_name", sa.String(80), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("schema_version", sa.String(16), nullable=False),
        sa.Column("package_format", sa.String(40), nullable=False),
        sa.Column("input_schema", sa.String(80), nullable=False),
        sa.Column("archive_sha256", sa.String(64), nullable=False, unique=True),
        sa.Column("manifest_sha256", sa.String(64), nullable=False),
        sa.Column("source_filename", sa.String(255), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("storage_path", sa.String(255), nullable=False),
        sa.Column("manifest", sa.JSON(), nullable=False),
        sa.Column("capabilities", sa.JSON(), nullable=False),
        sa.Column("validation", sa.JSON(), nullable=False),
        sa.Column("validated_at", sa.DateTime(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.UniqueConstraint("dataset_id", "version", name="uq_representation_data_packages_version"),
    )
    op.create_index("ix_representation_data_packages_dataset_id", "representation_data_packages", ["dataset_id"])
    op.create_table(
        "representation_runs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("model_package_id", sa.String(36), nullable=False),
        sa.Column("data_package_id", sa.String(36), nullable=False),
        sa.Column("mode", sa.String(16), nullable=False),
        sa.Column("scope", sa.String(120), nullable=False),
        sa.Column("seed", sa.Integer(), nullable=True),
        sa.Column("tasks", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("input_snapshot", sa.JSON(), nullable=False),
        sa.Column("result", sa.JSON(), nullable=True),
        sa.Column("error", sa.JSON(), nullable=True),
        sa.Column("idempotency_key", sa.String(200), nullable=True, unique=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("finished_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["model_package_id"], ["representation_model_packages.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["data_package_id"], ["representation_data_packages.id"], ondelete="RESTRICT"),
        sa.CheckConstraint("mode IN ('infer', 'evaluate')", name="ck_representation_runs_mode"),
        sa.CheckConstraint("status IN ('queued', 'running', 'succeeded', 'failed')", name="ck_representation_runs_status"),
    )
    op.create_index("ix_representation_runs_model_package_id", "representation_runs", ["model_package_id"])
    op.create_index("ix_representation_runs_data_package_id", "representation_runs", ["data_package_id"])
    op.create_index("ix_representation_runs_status", "representation_runs", ["status"])


def downgrade():
    op.drop_index("ix_representation_runs_status", table_name="representation_runs")
    op.drop_index("ix_representation_runs_data_package_id", table_name="representation_runs")
    op.drop_index("ix_representation_runs_model_package_id", table_name="representation_runs")
    op.drop_table("representation_runs")
    op.drop_index("ix_representation_data_packages_dataset_id", table_name="representation_data_packages")
    op.drop_table("representation_data_packages")
    op.drop_index("ix_representation_model_packages_model_id", table_name="representation_model_packages")
    op.drop_table("representation_model_packages")

