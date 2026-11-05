from backend.db.database import SessionLocal
from backend.db.init_db import ensure_schema
from backend.db.models import LOCAL_OWNER
from backend.schemas.search import UserContext
from backend.services.profile import get_profile


def load_user_context(owner: str = LOCAL_OWNER) -> UserContext:
    ensure_schema()
    with SessionLocal() as db:
        p = get_profile(db, owner)
        db.commit()
    return UserContext(
        country=p.country,
        currency=p.currency,
        excluded_stores=p.excluded_stores,
        postal_code=p.postal_code,
        regions=p.prefs.regions,
        max_delivery_days=p.prefs.max_delivery_days,
        min_warranty_months=p.prefs.min_warranty_months,
        language=p.prefs.language,
    )
