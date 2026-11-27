from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from backend.db import models  # noqa: F401  (regista as tabelas)
from backend.db.database import Base
from backend.db.models import PriceHistory, Product
from backend.services.favorites import (
    FavoriteError,
    add_favorite,
    list_favorites,
    remove_favorite,
    set_target_price,
)


@pytest.fixture
def db():
    engine = create_engine("sqlite://")          # base em memória: não toca em shopping.db
    Base.metadata.create_all(bind=engine)
    with Session(engine) as session:
        session.add(Product(store="pcdiga", external_id="p1", title="Placa A", url="https://x/a"))
        session.commit()
        yield session


def test_add_cria_favorito_e_pasta(db):
    fav = add_favorite(db, "pcdiga", "p1", folder_name="Build PC", note="boa", target_price=400)
    assert fav.id
    assert fav.folder.name == "Build PC"
    assert fav.target_price == 400


def test_add_repetido_atualiza_sem_duplicar(db):
    a = add_favorite(db, "pcdiga", "p1", note="1")
    b = add_favorite(db, "pcdiga", "p1", note="2")
    items = list_favorites(db)
    assert a.id == b.id
    assert len(items) == 1
    assert items[0].note == "2"


def test_produto_inexistente(db):
    with pytest.raises(FavoriteError):
        add_favorite(db, "pcdiga", "nao-existe")


def test_preco_alvo_invalido(db):
    with pytest.raises(FavoriteError):
        add_favorite(db, "pcdiga", "p1", target_price=0)


def test_ultimo_preco_e_abaixo_do_alvo(db):
    now = datetime.now(timezone.utc)
    prod = db.query(Product).first()
    db.add_all([
        PriceHistory(product_id=prod.id, price=500, total_cost=500, recorded_at=now - timedelta(days=1)),
        PriceHistory(product_id=prod.id, price=450, total_cost=450, recorded_at=now),
    ])
    db.commit()
    add_favorite(db, "pcdiga", "p1", target_price=460)
    item = list_favorites(db)[0]
    assert item.last_price == 450
    assert item.below_target


def test_remover(db):
    fav = add_favorite(db, "pcdiga", "p1")
    assert remove_favorite(db, fav.id) is True
    assert list_favorites(db) == []
    assert remove_favorite(db, fav.id) is False


def test_limpar_preco_alvo(db):
    fav = add_favorite(db, "pcdiga", "p1", target_price=300)
    set_target_price(db, fav.id, None)
    assert list_favorites(db)[0].target_price is None

def test_preco_alvo_nan_ou_infinito_e_recusado(db):
    for bad in (float("nan"), float("inf"), -1, 0):
        with pytest.raises(FavoriteError):
            add_favorite(db, "pcdiga", "p1", target_price=bad)
    fav = add_favorite(db, "pcdiga", "p1", target_price=10)
    with pytest.raises(FavoriteError):
        set_target_price(db, fav.id, float("nan"))


def test_pasta_criada_em_paralelo_devolve_a_existente(db, monkeypatch):
    """Dois pedidos criam a mesma pasta: o segundo leva IntegrityError e tem de devolver a pasta já criada."""
    from backend.db.models import FavoriteFolder
    from backend.services import favorites as favs
    existing = FavoriteFolder(owner="local", name="Corrida")
    db.add(existing)
    db.commit()
    first = {"v": True}
    real = db.scalars

    def blind_first(stmt, *a, **k):                       # o 1.º SELECT da pasta não a vê (ainda não estava gravada)
        if first["v"] and "favorite_folders" in str(stmt) and "count" not in str(stmt).lower():
            first["v"] = False
            class R:
                def first(self): return None
            return R()
        return real(stmt, *a, **k)
    monkeypatch.setattr(db, "scalars", blind_first)
    folder = favs.create_folder(db, "Corrida")
    assert folder.id == existing.id
