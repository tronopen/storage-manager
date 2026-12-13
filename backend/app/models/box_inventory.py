from datetime import datetime
from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Integer, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class BoxInventory(Base):
    __tablename__ = "box_inventory"

    __table_args__ = (
        UniqueConstraint("box_id", "item_id", name="uq_box_inventory_item"),
        CheckConstraint("quantity > 0", name="ck_inventory_quantity_positive"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    box_id: Mapped[int] = mapped_column(
        ForeignKey("boxes.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    item_id: Mapped[int] = mapped_column(
        ForeignKey("items.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    box: Mapped["Box"] = relationship(back_populates="inventory")
    item: Mapped["Item"] = relationship(back_populates="inventory")
