from sqlalchemy import func
from sqlalchemy.orm import Session
from app.models.category import Category
from app.schemas.category import CategoryCreate
from app.services.normalize import normalize_name

def get_categories(db: Session) -> list[Category]:
    return db.query(Category).order_by(Category.id).all()

def get_category(db: Session, category_id: int) -> Category | None:
    return db.query(Category).filter(Category.id == category_id).first()

def create_category(db: Session, data: CategoryCreate) -> Category:
    # Check if a category with the same normalized name already exists
    # Wait, categories table has 'name' string(100). Let's check name case-insensitively or normalized.
    # The requirement says: "409 si ya existe una con el mismo nombre sin distinguir mayúsculas/acentos (valida en el servicio)".
    norm_new = normalize_name(data.name)
    existing = db.query(Category).all()
    for cat in existing:
        if normalize_name(cat.name) == norm_new:
            raise ValueError(f"Category with normalized name '{norm_new}' already exists.")

    if data.parent_id is not None:
        parent = get_category(db, data.parent_id)
        if not parent:
            raise ValueError("Parent category not found.")

    category = Category(
        name=data.name,
        parent_id=data.parent_id,
    )
    db.add(category)
    db.commit()
    db.refresh(category)
    return category
