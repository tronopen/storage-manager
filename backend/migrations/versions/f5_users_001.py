"""f5_users

Revision ID: f5_users_001
Revises: f3_adjust_001
Create Date: 2026-12-14 00:00:00.000000

Local web users (username/password) plus Home Assistant SSO links.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "f5_users_001"
down_revision: Union[str, Sequence[str], None] = "f3_adjust_001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "web_users",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("username", sa.String(length=100), nullable=False),
        sa.Column("username_norm", sa.String(length=100), nullable=False),
        sa.Column("password_hash", sa.Text(), nullable=True),
        sa.Column(
            "role",
            sa.String(length=10),
            server_default="viewer",
            nullable=False,
        ),
        sa.Column(
            "active",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.Column("ha_user_id", sa.String(length=255), nullable=True),
        sa.Column("display_name", sa.String(length=255), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("username_norm", name="uq_web_users_username_norm"),
        sa.UniqueConstraint("ha_user_id", name="uq_web_users_ha_user_id"),
        sa.CheckConstraint(
            "role IN ('admin', 'viewer')",
            name="ck_web_users_role_valid",
        ),
    )
    op.create_index("ix_web_users_ha_user_id", "web_users", ["ha_user_id"])


def downgrade() -> None:
    op.drop_index("ix_web_users_ha_user_id", table_name="web_users")
    op.drop_table("web_users")
