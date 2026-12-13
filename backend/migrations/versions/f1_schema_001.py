"""f1_schema

Revision ID: f1_schema_001
Revises: c3fbe4a2c064
Create Date: 2026-12-13 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'f1_schema_001'
down_revision: Union[str, Sequence[str], None] = 'c3fbe4a2c064'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. CREATE EXTENSION IF NOT EXISTS pg_trgm;
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm;")

    # 2. boxes: add token, created_at, updated_at, capacity_note
    op.add_column('boxes', sa.Column('token', sa.Uuid(), server_default=sa.text('gen_random_uuid()'), nullable=False))
    op.create_unique_constraint('uq_boxes_token', 'boxes', ['token'])

    op.add_column('boxes', sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False))
    op.add_column('boxes', sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False))
    op.add_column('boxes', sa.Column('capacity_note', sa.String(length=100), nullable=True))
    # Robustez: permitir altas por SQL directo o import CSV sin especificar estas columnas
    op.alter_column('boxes', 'active', server_default=sa.text('true'))

    # 3. items: add normalized, unit, active; category_id NOT NULL; normalized NOT NULL + UNIQUE
    op.add_column('items', sa.Column('normalized', sa.String(length=200), nullable=True))
    op.execute("UPDATE items SET normalized = lower(name) WHERE normalized IS NULL;")
    op.alter_column('items', 'normalized', nullable=False)
    op.create_unique_constraint('uq_items_normalized', 'items', ['normalized'])

    op.add_column('items', sa.Column('unit', sa.String(length=20), server_default='ud', nullable=False))
    op.add_column('items', sa.Column('active', sa.Boolean(), server_default='true', nullable=False))
    op.alter_column('items', 'attributes', server_default=sa.text("'{}'::jsonb"))
    
    op.alter_column('items', 'category_id', nullable=False)

    # 4. New table item_alias
    op.create_table('item_alias',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('item_id', sa.Integer(), nullable=False),
        sa.Column('alias_normalized', sa.String(length=200), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['item_id'], ['items.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('alias_normalized')
    )

    # 5. box_inventory: add updated_at
    op.add_column('box_inventory', sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False))

    # 6. movements: add CHECK constraints ck_movement_boxes_coherent and ck_movement_source_valid
    op.create_check_constraint(
        'ck_movement_source_valid',
        'movements',
        "source IN ('WEB', 'NFC', 'HA', 'API', 'IMPORT')"
    )
    op.create_check_constraint(
        'ck_movement_boxes_coherent',
        'movements',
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
        """
    )

    # 7. Trigram GIN index on items.name (gin_trgm_ops)
    op.execute("CREATE INDEX ix_items_name_trgm ON items USING gin (name gin_trgm_ops);")


def downgrade() -> None:
    # Reverse 7: drop trgm index
    op.execute("DROP INDEX IF EXISTS ix_items_name_trgm;")
    # Reverse 6: drop movements check constraints
    op.drop_constraint('ck_movement_boxes_coherent', 'movements', type_='check')
    op.drop_constraint('ck_movement_source_valid', 'movements', type_='check')

    # Reverse 5: drop box_inventory.updated_at
    op.drop_column('box_inventory', 'updated_at')

    # Reverse 4: drop table item_alias
    op.drop_table('item_alias')

    # Reverse 3: items columns and constraints
    op.alter_column('items', 'attributes', server_default=None)
    op.alter_column('items', 'category_id', nullable=True)
    op.drop_column('items', 'active')
    op.drop_column('items', 'unit')
    op.drop_constraint('uq_items_normalized', 'items', type_='unique')
    op.drop_column('items', 'normalized')

    # Reverse 2: boxes columns and constraints
    op.alter_column('boxes', 'active', server_default=None)
    op.drop_column('boxes', 'capacity_note')
    op.drop_column('boxes', 'updated_at')
    op.drop_column('boxes', 'created_at')
    op.drop_constraint('uq_boxes_token', 'boxes', type_='unique')
    op.drop_column('boxes', 'token')

    # Note: pg_trgm extension is NOT dropped in downgrade per instructions.
