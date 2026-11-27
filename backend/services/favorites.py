import math
from typing import Optional

from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.db.models import LOCAL_OWNER, Favorite, FavoriteFolder, PriceHistory, Product


class FavoriteError(Exception):
    """Erro de regras (produto inexistente, preço-alvo inválido, etc.)."""


class FavoriteItem(BaseModel):
    id: int
    folder: str
    store: str
    external_id: str
    title: str
    url: str
    image_url: Optional[str] = None
    note: Optional[str] = None
    target_price: Optional[float] = None
    last_price: Optional[float] = None     # último preço registado no histórico
    below_target: bool = False             # último preço <= preço-alvo


MAX_FOLDERS_PER_OWNER = 50
MAX_FAVORITES_PER_OWNER = 500
MAX_FOLDER_NAME = 100


def _check_target(target_price: Optional[float]) -> None:
    """None limpa/ignora o alvo; senão tem de ser um número finito maior que zero (NaN passava `<= 0`)."""
    if target_price is not None and (not math.isfinite(target_price) or target_price <= 0):
        raise FavoriteError("O preço-alvo tem de ser maior que zero.")


def list_folders(db: Session, owner: str = LOCAL_OWNER) -> list[FavoriteFolder]:
    return list(db.scalars(select(FavoriteFolder).where(FavoriteFolder.owner == owner).order_by(FavoriteFolder.name)))


def create_folder(db: Session, name: str, owner: str = LOCAL_OWNER) -> FavoriteFolder:
    """Cria a pasta deste dono, ou devolve a existente se o nome já existir."""
    name = name.strip()
    if not name:
        raise FavoriteError("O nome da pasta não pode estar vazio.")
    if len(name) > MAX_FOLDER_NAME:
        raise FavoriteError(f"O nome da pasta pode ter no máximo {MAX_FOLDER_NAME} caracteres.")
    folder = db.scalars(select(FavoriteFolder).where(FavoriteFolder.owner == owner, FavoriteFolder.name == name)).first()
    if folder is None:
        n = db.scalar(select(func.count()).select_from(FavoriteFolder).where(FavoriteFolder.owner == owner)) or 0
        if n >= MAX_FOLDERS_PER_OWNER:
            raise FavoriteError(f"Limite de {MAX_FOLDERS_PER_OWNER} pastas atingido.")
        folder = FavoriteFolder(owner=owner, name=name)
        db.add(folder)
        try:
            db.commit()
        except IntegrityError:                    # outro pedido criou a mesma pasta ao mesmo tempo (UNIQUE owner+name)
            db.rollback()
            folder = db.scalars(select(FavoriteFolder).where(FavoriteFolder.owner == owner, FavoriteFolder.name == name)).first()
            if folder is None:
                raise
    return folder


def _own_favorite(db: Session, favorite_id: int, owner: str) -> Optional[Favorite]:
    """O favorito só existe para quem o criou: um id de outra pessoa responde como 'não encontrado'."""
    fav = db.get(Favorite, favorite_id)
    return fav if fav is not None and fav.folder.owner == owner else None


def add_favorite(
    db: Session,
    store: str,
    external_id: str,
    folder_name: str = "Geral",
    note: Optional[str] = None,
    target_price: Optional[float] = None,
    owner: str = LOCAL_OWNER,
) -> Favorite:
    """Guarda um produto numa pasta deste dono. Se já lá estiver, só atualiza a nota e o preço-alvo
    que forem indicados. O produto tem de existir na BD (é guardado ao pesquisar)."""
    _check_target(target_price)
    if note is not None and len(note) > 1000:
        raise FavoriteError("A nota pode ter no máximo 1000 caracteres.")

    product = db.scalars(
        select(Product).where(Product.store == store, Product.external_id == external_id)
    ).first()
    if product is None:
        raise FavoriteError("Produto não encontrado na base de dados. Pesquisa-o primeiro.")

    folder = create_folder(db, folder_name, owner)
    fav = db.scalars(
        select(Favorite).where(Favorite.folder_id == folder.id, Favorite.product_id == product.id)
    ).first()

    if fav is None:
        total = db.scalar(
            select(func.count()).select_from(Favorite).join(FavoriteFolder).where(FavoriteFolder.owner == owner)
        ) or 0
        if total >= MAX_FAVORITES_PER_OWNER:
            raise FavoriteError(f"Limite de {MAX_FAVORITES_PER_OWNER} favoritos atingido.")
        fav = Favorite(folder_id=folder.id, product_id=product.id, note=note, target_price=target_price)
        db.add(fav)
    else:
        if note is not None:
            fav.note = note
        if target_price is not None:
            fav.target_price = target_price
    try:
        db.commit()
    except IntegrityError:                        # o mesmo produto foi guardado em paralelo (UNIQUE pasta+produto): atualiza o existente
        db.rollback()
        fav = db.scalars(select(Favorite).where(Favorite.folder_id == folder.id, Favorite.product_id == product.id)).first()
        if fav is None:
            raise
        if note is not None:
            fav.note = note
        if target_price is not None:
            fav.target_price = target_price
        db.commit()
    return fav


def set_target_price(db: Session, favorite_id: int, target_price: Optional[float], owner: str = LOCAL_OWNER) -> Favorite:
    """Define o preço-alvo de um favorito deste dono. None limpa o alvo."""
    _check_target(target_price)
    fav = _own_favorite(db, favorite_id, owner)
    if fav is None:
        raise FavoriteError("Favorito não encontrado.")
    fav.target_price = target_price
    db.commit()
    return fav


def remove_favorite(db: Session, favorite_id: int, owner: str = LOCAL_OWNER) -> bool:
    fav = _own_favorite(db, favorite_id, owner)
    if fav is None:
        return False
    db.delete(fav)
    db.commit()
    return True


def list_favorites(db: Session, folder_name: Optional[str] = None, owner: str = LOCAL_OWNER) -> list[FavoriteItem]:
    stmt = select(Favorite).join(FavoriteFolder).where(FavoriteFolder.owner == owner).order_by(
        FavoriteFolder.name, Favorite.created_at.desc()
    )
    if folder_name:
        stmt = stmt.where(FavoriteFolder.name == folder_name)

    items: list[FavoriteItem] = []
    for fav in db.scalars(stmt):
        prod = fav.product
        last = db.scalars(
            select(PriceHistory)
            .where(PriceHistory.product_id == prod.id)
            .order_by(PriceHistory.recorded_at.desc())
        ).first()
        last_price = last.price if last else None
        below = (
            last_price is not None
            and fav.target_price is not None
            and last_price <= fav.target_price
        )
        items.append(FavoriteItem(
            id=fav.id, folder=fav.folder.name, store=prod.store,
            external_id=prod.external_id, title=prod.title, url=prod.url,
            image_url=prod.image_url, note=fav.note, target_price=fav.target_price,
            last_price=last_price, below_target=below,
        ))
    return items


def favorite_histories(db: Session, favorite_ids: list[int], owner: Optional[str] = None) -> dict[int, list[float]]:
    """Preços registados de cada favorito, do mais antigo para o mais recente (para o gráfico de cada cartão)."""
    if not favorite_ids:
        return {}
    query = (
        select(Favorite.id, PriceHistory.price)
        .join(PriceHistory, PriceHistory.product_id == Favorite.product_id)
        .where(Favorite.id.in_(favorite_ids))
        .order_by(PriceHistory.recorded_at)
    )
    if owner is not None:                                   # defesa em profundidade: nunca devolve o histórico de favoritos alheios
        query = query.join(FavoriteFolder, FavoriteFolder.id == Favorite.folder_id).where(FavoriteFolder.owner == owner)
    rows = db.execute(query).all()
    out: dict[int, list[float]] = {}
    for fid, price in rows:
        out.setdefault(fid, []).append(price)
    return out
