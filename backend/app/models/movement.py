from datetime import datetime
from typing import Optional

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class Movement(Base):
    __tablename__ = "movements"

    __table_args__ = (
        CheckConstraint(
            "quantity > 0 OR (movement_type = 'ADJUST' AND quantity >= 0)",
            name="ck_movement_quantity_positive",
        ),
        CheckConstraint(
            "movement_type IN ('ADD', 'REMOVE', 'TRANSFER', 'ADJUST')",
            name="ck_movement_type_valid",
        ),
        CheckConstraint(
            "source IN ('WEB', 'NFC', 'HA', 'API', 'IMPORT')",
            name="ck_movement_source_valid",
        ),
        CheckConstraint(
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
            name="ck_movement_boxes_coherent",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)

    item_id: Mapped[int] = mapped_column(
        ForeignKey("items.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    movement_type: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
    )

    source_box_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("boxes.id", ondelete="RESTRICT"),
        nullable=True,
    )

    destination_box_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("boxes.id", ondelete="RESTRICT"),
        nullable=True,
    )

    quantity: Mapped[int] = mapped_column(Integer, nullable=False)

    source: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
        default="WEB",
    )

    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    item: Mapped["Item"] = relationship(back_populates="movements")

    source_box: Mapped[Optional["Box"]] = relationship(
        foreign_keys=[source_box_id],
    )

    destination_box: Mapped[Optional["Box"]] = relationship(
        foreign_keys=[destination_box_id],
    )
