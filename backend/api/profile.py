from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from backend.db.database import get_db
from backend.services.profile import ProfileData, ProfileError, get_profile, save_profile, update_profile

router = APIRouter(prefix="/profile", tags=["perfil"])


@router.get("", response_model=ProfileData)
def read_profile(db: Session = Depends(get_db)) -> ProfileData:
    data = get_profile(db)
    db.commit()
    return data


@router.put("", response_model=ProfileData)
def replace_profile(data: ProfileData, db: Session = Depends(get_db)) -> ProfileData:
    return save_profile(db, data)


@router.patch("", response_model=ProfileData)
def patch_profile(changes: dict, db: Session = Depends(get_db)) -> ProfileData:
    try:
        return update_profile(db, **changes)
    except ProfileError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
