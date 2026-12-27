"""Touch-ups' tables

`touchup_fixes` holds each file's fixes by fingerprint and kind; `touchup_headers` the corrected header built from
them, by fingerprint, with an index by state for those waiting to be built.

Revision ID: touchups_0001
Revises:
Create Date: 2026-12-14
"""
import sqlalchemy as sa
from alembic import op

revision = "touchups_0001"
down_revision = None
branch_labels = ("touchups",)
# No `depends_on` a core revision: a plugin's migrations run only once the core's are done.
depends_on = None


def upgrade():
    op.create_table(
        "touchup_fixes",
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("value", sa.String(32), nullable=False),
        sa.Column("set_at", sa.DateTime, nullable=False),
        sa.PrimaryKeyConstraint("fingerprint", "kind"),
        sqlite_with_rowid=False,
    )
    op.create_table(
        "touchup_headers",
        sa.Column("fingerprint", sa.String(64), primary_key=True),
        sa.Column("fixes", sa.String(64), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("error", sa.Text),
        sa.Column("start", sa.Integer),
        sa.Column("length", sa.Integer),
        sa.Column("size", sa.Integer),
        sa.Column("mtime", sa.Float),
        sa.Column("built_at", sa.DateTime),
    )
    op.create_index("ix_touchup_headers_state", "touchup_headers", ["state", "fingerprint"])


def downgrade():
    op.drop_index("ix_touchup_headers_state", "touchup_headers")
    op.drop_table("touchup_headers")
    op.drop_table("touchup_fixes")
