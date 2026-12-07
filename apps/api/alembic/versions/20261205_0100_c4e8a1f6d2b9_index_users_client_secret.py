"""Index users.client_secret for the API-key lookup (MED-156)

Revision ID: c4e8a1f6d2b9
Revises: b8d1f3a5c7e9
Create Date: 2026-12-05 01:00:00

API-key authentication compared the bearer token against every active user (all rows loaded
per request). It now looks the secret up directly, which needs this index. Not unique on
purpose: a duplicate secret in an unknown database would make the upgrade fail at boot.
Idempotent: SQLite clients bootstrapped by create_all + stamp already have it.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "c4e8a1f6d2b9"
down_revision: Union[str, None] = "b8d1f3a5c7e9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

INDEX = "ix_users_client_secret"


def _has_index() -> bool:
    return any(ix["name"] == INDEX for ix in sa.inspect(op.get_bind()).get_indexes("users"))


def upgrade() -> None:
    if not _has_index():
        op.create_index(INDEX, "users", ["client_secret"], unique=False)


def downgrade() -> None:
    if _has_index():
        op.drop_index(INDEX, table_name="users")
