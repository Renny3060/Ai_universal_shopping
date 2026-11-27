from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.db import models  # noqa: F401
from backend.db.database import Base
from backend.db.models import SearchCache
from backend.services import cache


@pytest.fixture
def factory(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    f = sessionmaker(bind=engine, autoflush=False)
    monkeypatch.setattr(cache, "SessionLocal", f)
    return f


def _count(f):
    with f() as db:
        return db.scalar(select(func.count()).select_from(SearchCache))


def test_set_e_get(factory):
    cache.set_cached("k", "loja", {"a": 1})
    assert cache.get_cached("k") == {"a": 1}
    cache.set_cached("k", "loja", {"a": 2})
    assert cache.get_cached("k") == {"a": 2} and _count(factory) == 1


def test_purge_expired_apaga_so_as_expiradas(factory):
    cache.set_cached("velha", "l", {}, ttl_minutes=1)
    cache.set_cached("nova", "l", {}, ttl_minutes=60)
    n = cache.purge_expired(datetime.now(timezone.utc) + timedelta(minutes=5))
    assert n == 1 and cache.get_cached("nova") == {} and _count(factory) == 1


def test_set_cached_limpa_expiradas_de_tempos_a_tempos(factory, monkeypatch):
    monkeypatch.setattr(cache, "PURGE_EVERY", 3)
    monkeypatch.setattr(cache, "_writes", 0)
    with factory() as db:
        past = datetime.now(timezone.utc) - timedelta(hours=1)
        db.add(SearchCache(cache_key="x", store="l", payload={}, created_at=past, expires_at=past))
        db.commit()
    for i in range(3):
        cache.set_cached(f"k{i}", "l", {})
    assert _count(factory) == 3                              # a expirada "x" saiu


def test_corrida_na_mesma_chave_atualiza_em_vez_de_rebentar(factory, monkeypatch):
    """Duas threads criam a mesma chave: a segunda leva IntegrityError (UNIQUE) e deve repetir como atualização."""
    real = cache.SessionLocal
    state = {"first": True}

    class Racy:
        def __call__(self):
            db = real()
            if state["first"]:
                state["first"] = False
                orig = db.query

                def query(*a, **k):                           # o SELECT não vê nada (a outra thread ainda não gravou)...
                    q = orig(*a, **k)
                    with real() as other:                    # ...e entretanto a outra thread grava a chave
                        other.add(SearchCache(cache_key="k", store="l", payload={"v": "outra"},
                                              created_at=datetime.now(timezone.utc),
                                              expires_at=datetime.now(timezone.utc) + timedelta(minutes=5)))
                        other.commit()
                    db.query = orig
                    class Empty:
                        def filter_by(self, **kw):
                            return self
                        def first(self):
                            return None
                    return Empty()
                db.query = query
            return db

    monkeypatch.setattr(cache, "SessionLocal", Racy())
    cache.set_cached("k", "l", {"v": "minha"})
    assert cache.get_cached("k") == {"v": "minha"} and _count(factory) == 1
