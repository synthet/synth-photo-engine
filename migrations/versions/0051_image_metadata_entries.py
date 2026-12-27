"""Add custom metadata entries per photo (af-1bg5x)."""
from alembic import op

revision = "0051"
down_revision = "0050"
branch_labels = None
depends_on = None

METADATA_ENTRIES_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS image_metadata_entries (
    id BIGSERIAL PRIMARY KEY,
    image_id INTEGER NOT NULL REFERENCES images(id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK (kind ~ '^[a-z][a-z0-9_]{0,63}$'),
    source TEXT NOT NULL CHECK (char_length(source) BETWEEN 1 AND 128),
    name TEXT NOT NULL DEFAULT '' CHECK (char_length(name) <= 128),
    version TEXT NOT NULL DEFAULT '' CHECK (char_length(version) <= 64),
    content TEXT,
    data JSONB NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(data) = 'object'),
    provenance JSONB NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(provenance) = 'object'),
    embedding vector,
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT uq_image_metadata_entries_key UNIQUE (image_id, kind, source, name, version)
);
CREATE INDEX IF NOT EXISTS ix_image_metadata_entries_set
    ON image_metadata_entries (kind, source, name, version);
"""


def upgrade():
    op.get_bind().exec_driver_sql(METADATA_ENTRIES_SCHEMA_SQL)


def downgrade():
    op.get_bind().exec_driver_sql("DROP TABLE IF EXISTS image_metadata_entries")
