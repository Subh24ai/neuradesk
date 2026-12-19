"""Add org_configs.itsm_secret_enc and org_configs.support_email.

Revision ID: n4h5i6j7k8l9
Revises: m3g4h5i6j7k8
Create Date: 2026-12-19
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision: str = "n4h5i6j7k8l9"
down_revision = "m3g4h5i6j7k8"
branch_labels = None
depends_on = None

_COLUMNS = {"itsm_secret_enc": sa.Text(), "support_email": sa.String(length=255)}


def upgrade() -> None:
    """Add the columns (idempotent — create_all may already have added them)."""
    present = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("org_configs")}
    for name, kind in _COLUMNS.items():
        if name not in present:
            op.add_column("org_configs", sa.Column(name, kind, nullable=True))


def downgrade() -> None:
    """Drop the columns."""
    for name in _COLUMNS:
        op.drop_column("org_configs", name)
