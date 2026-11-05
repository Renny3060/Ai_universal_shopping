from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from backend.db.database import get_db
from backend.services.alerts import Alert, check_alerts
from backend.services.favorites import (
    FavoriteError, FavoriteItem, add_favorite, create_folder, list_favorites, list_folders,
    remove_favorite, set_target_price,
)

router = APIRouter(prefix="/favorites", tags=["favoritos"])


class FolderIn(BaseModel):
    name: str


class FavoriteIn(BaseModel):
    store: str
    external_id: str
    folder: str = "Geral"
    note: Optional[str] = None
    target_price: Optional[float] = None


class TargetIn(BaseModel):
    target_price: Optional[float] = None       # null limpa o alvo


@router.get("/folders")
def folders(db: Session = Depends(get_db)) -> list[dict]:
    return [{"id": f.id, "name": f.name} for f in list_folders(db)]


@router.post("/folders", status_code=201)
def new_folder(body: FolderIn, db: Session = Depends(get_db)) -> dict:
    try:
        f = create_folder(db, body.name)
    except FavoriteError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    return {"id": f.id, "name": f.name}


@router.get("", response_model=list[FavoriteItem])
def favorites(folder: Optional[str] = None, db: Session = Depends(get_db)) -> list[FavoriteItem]:
    return list_favorites(db, folder)


@router.post("", status_code=201)
def save_favorite(body: FavoriteIn, db: Session = Depends(get_db)) -> dict:
    try:
        fav = add_favorite(db, body.store, body.external_id, body.folder, body.note, body.target_price)
    except FavoriteError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    return {"id": fav.id}


@router.patch("/{favorite_id}/target")
def change_target(favorite_id: int, body: TargetIn, db: Session = Depends(get_db)) -> dict:
    try:
        fav = set_target_price(db, favorite_id, body.target_price)
    except FavoriteError as e:
        status = 404 if "não encontrado" in str(e) else 422
        raise HTTPException(status_code=status, detail=str(e)) from e
    return {"id": fav.id, "target_price": fav.target_price}


@router.delete("/{favorite_id}", status_code=204)
def delete_favorite(favorite_id: int, db: Session = Depends(get_db)) -> None:
    if not remove_favorite(db, favorite_id):
        raise HTTPException(status_code=404, detail="Favorito não encontrado.")


@router.get("/alerts/all", response_model=list[Alert])
def alerts(db: Session = Depends(get_db)) -> list[Alert]:
    return check_alerts(db)


@router.post("/refresh")
def refresh_prices(db: Session = Depends(get_db)) -> dict:
    """Agente 17: abre a página de cada favorito, lê o preço e grava no histórico (alimenta os alertas)."""
    from backend.services.price_refresh import refresh_favorites
    return refresh_favorites(db)
