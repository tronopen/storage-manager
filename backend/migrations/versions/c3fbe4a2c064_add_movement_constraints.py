"""add_movement_constraints

Revision ID: c3fbe4a2c064
Revises: 54a0592c4893
"""

from typing import Sequence, Union

from alembic import op

revision: str = "c3fbe4a2c064"
down_revision: Union[str, Sequence[str], None] = "54a0592c4893"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_check_constraint(
        "ck_movement_quantity_positive",
        "movements",
        "quantity > 0",
    )

    op.create_check_constraint(
        "ck_movement_type_valid",
        "movements",
        "movement_type IN ('ADD', 'REMOVE', 'TRANSFER', 'ADJUST')",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_movement_type_valid",
        "movements",
        type_="check",
    )

    op.drop_constraint(
        "ck_movement_quantity_positive",
        "movements",
        type_="check",
    )
