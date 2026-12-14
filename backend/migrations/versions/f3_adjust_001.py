"""f3_adjust

Revision ID: f3_adjust_001
Revises: f1_schema_001
Create Date: 2026-12-14 00:00:00.000000

ADJUST registra una cantidad contada en una caja concretada (recuento), por lo
que admite quantity = 0 y exige destination_box_id con source_box_id vacío.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "f3_adjust_001"
down_revision: Union[str, Sequence[str], None] = "f1_schema_001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_constraint("ck_movement_quantity_positive", "movements", type_="check")
    op.create_check_constraint(
        "ck_movement_quantity_positive",
        "movements",
        "quantity > 0 OR (movement_type = 'ADJUST' AND quantity >= 0)",
    )
    op.drop_constraint("ck_movement_boxes_coherent", "movements", type_="check")
    op.create_check_constraint(
        "ck_movement_boxes_coherent",
        "movements",
        """
        (
          (movement_type = 'ADD' AND destination_box_id IS NOT NULL AND source_box_id IS NULL)
          OR
          (movement_type = 'REMOVE' AND source_box_id IS NOT NULL AND destination_box_id IS NULL)
          OR
          (movement_type = 'TRANSFER' AND source_box_id IS NOT NULL AND destination_box_id IS NOT NULL AND source_box_id <> destination_box_id)
          OR
          (movement_type = 'ADJUST' AND destination_box_id IS NOT NULL AND source_box_id IS NULL)
        )
        """,
    )


def downgrade() -> None:
    op.drop_constraint("ck_movement_boxes_coherent", "movements", type_="check")
    op.create_check_constraint(
        "ck_movement_boxes_coherent",
        "movements",
        """
        (
          (movement_type = 'ADD' AND destination_box_id IS NOT NULL AND source_box_id IS NULL)
          OR
          (movement_type = 'REMOVE' AND source_box_id IS NOT NULL AND destination_box_id IS NULL)
          OR
          (movement_type = 'TRANSFER' AND source_box_id IS NOT NULL AND destination_box_id IS NOT NULL AND source_box_id <> destination_box_id)
          OR
          (movement_type = 'ADJUST')
        )
        """,
    )
    op.drop_constraint("ck_movement_quantity_positive", "movements", type_="check")
    op.create_check_constraint(
        "ck_movement_quantity_positive",
        "movements",
        "quantity > 0",
    )
