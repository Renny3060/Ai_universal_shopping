import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.db import models  # noqa: F401
from backend.db.database import Base
from backend.db.models import PriceHistory, Product
from backend.schemas.product import ProductResult
from backend.services import price_tracker as pt

CFG = {"loja": {"region": "EU"}}


@pytest.fixture
def factory(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    f = sessionmaker(bind=engine, autoflush=False)
    monkeypatch.setattr(pt, "SessionLocal", f)
    return f


def _r(price=10.0, ext="a"):
    return ProductResult(store="loja", external_id=ext, title="T", url="https://x/a", price=price)


def _n(f, model):
    with f() as db:
        return db.scalar(select(func.count()).select_from(model))


def test_grava_produto_e_preco_uma_vez(factory):
    assert pt.save_results([_r()], CFG) == 1
    assert pt.save_results([_r()], CFG) == 0                  # mesmo preço, há pouco: não repete
    assert pt.save_results([_r(9.0)], CFG) == 1
    assert _n(factory, Product) == 1 and _n(factory, PriceHistory) == 2


def test_artigo_repetido_no_mesmo_lote_so_grava_um_preco(factory):
    assert pt.save_results([_r(), _r()], CFG) == 1
    assert _n(factory, PriceHistory) == 1


def test_produto_criado_em_paralelo_nao_deita_abaixo_o_lote(factory, monkeypatch):
    """Entre o SELECT e o INSERT outra pesquisa grava o mesmo artigo (UNIQUE loja+id): usa o existente."""
    real = factory
    with real() as other:
        other.add(Product(store="loja", external_id="a", title="outra", url="https://x/o"))
        other.commit()
    first = {"v": True}

    class Blind:
        def __call__(self):
            db = real()
            orig = db.query

            def query(model, *a, **k):
                q = orig(model, *a, **k)
                if model is Product and first["v"]:
                    first["v"] = False
                    class Empty:
                        def filter_by(self, **kw): return self
                        def first(self): return None
                    return Empty()
                return q
            db.query = query
            return db
    monkeypatch.setattr(pt, "SessionLocal", Blind())
    assert pt.save_results([_r(), _r(ext="b")], CFG) == 2
    assert _n(factory, Product) == 2


def test_produto_recusa_preco_nan_ou_infinito():
    from pydantic import ValidationError
    for bad in (float("nan"), float("inf")):
        with pytest.raises(ValidationError):
            _r(price=bad)
    with pytest.raises(ValidationError):
        ProductResult(store="l", external_id="a", title="T", url="https://x", price=1, shipping=float("nan"))
