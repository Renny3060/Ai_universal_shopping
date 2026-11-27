"""Limite do corpo da API, validação sem 500 com NaN, segredos fora do repr, init_db idempotente e histórico sempre em EUR."""
import json

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend import main
from backend.config import Settings
from backend.db import init_db as idb
from backend.db import models  # noqa: F401
from backend.db.database import Base
from backend.db.models import FavoriteFolder, PriceHistory, UserProfile
from backend.schemas.product import ProductResult
from backend.services import currency as fx
from backend.services import price_tracker as pt
from tests.test_api_hardening import make_client


def test_corpo_acima_do_limite_recebe_413(monkeypatch):
    with make_client(monkeypatch, api_key="") as c:
        r = c.post("/compare", content=b"x" * (main.MAX_BODY_BYTES + 1), headers={"content-type": "application/json"})
        assert r.status_code == 413


def test_corpo_chunked_sem_content_length_tambem_e_cortado(monkeypatch):
    def gen():
        for _ in range(3):
            yield b"x" * (main.MAX_BODY_BYTES // 2)
    with make_client(monkeypatch, api_key="") as c:
        r = c.post("/compare", content=gen(), headers={"content-type": "application/json"})
        assert r.status_code == 413


def test_nan_na_validacao_da_422_e_nao_500(monkeypatch):
    # json.dumps deixa passar NaN; antes o 422 automático rebentava a serializar o campo 'input'
    body = json.dumps({"items": [{"price": float("nan")}]})
    with make_client(monkeypatch, api_key="") as c:
        r = c.post("/compare", content=body, headers={"content-type": "application/json"})
        assert r.status_code == 422
        assert "input" not in json.dumps(r.json())


def test_segredos_nao_aparecem_no_repr():
    s = Settings(api_key="SEGREDO-API", smtp_password="SEGREDO-SMTP", serpapi_key="SEGREDO-SERP")
    shown = repr(s) + str(s)
    assert "SEGREDO" not in shown
    assert s.api_key == "SEGREDO-API"                          # o valor continua acessível


def test_init_db_duas_vezes_nao_duplica(monkeypatch):
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=eng)
    f = sessionmaker(bind=eng)
    monkeypatch.setattr(idb, "SessionLocal", f)
    monkeypatch.setattr(idb, "ensure_schema", lambda: None)
    idb.init_db()
    idb.init_db()
    with f() as db:
        assert db.scalar(select(func.count()).select_from(UserProfile)) == 1
        assert db.scalar(select(func.count()).select_from(FavoriteFolder)) == 2


@pytest.fixture
def factory(monkeypatch):
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=eng)
    f = sessionmaker(bind=eng, autoflush=False)
    monkeypatch.setattr(pt, "SessionLocal", f)
    monkeypatch.setattr(fx, "get_rates", lambda *a, **k: {"rates": {"EUR": 1.0, "USD": 2.0}})
    return f


def _r(price, currency, ext, shipping=None):
    return ProductResult(store="loja", external_id=ext, title="T", url="https://x/a", price=price, currency=currency, shipping=shipping)


def test_preco_noutra_moeda_e_gravado_em_eur(factory):
    assert pt.save_results([_r(20.0, "USD", "a", shipping=4.0)], {"loja": {"region": "EU"}}) == 1
    with factory() as db:
        h = db.scalars(select(PriceHistory)).one()
        assert h.currency == "EUR" and h.price == 10.0 and h.shipping == 2.0


def test_moeda_desconhecida_nao_e_gravada(factory):
    assert pt.save_results([_r(20.0, "XYZ", "b")], {"loja": {"region": "EU"}}) == 0
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(PriceHistory)) == 0
