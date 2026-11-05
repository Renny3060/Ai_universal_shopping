import shutil
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.orm import Session

from backend.db import models  # noqa: F401
from backend.db.database import Base
from backend.db.init_db import _folder_name_is_globally_unique, ensure_schema
from backend.db.models import LOCAL_OWNER, Favorite, FavoriteFolder, PriceHistory, Product
from backend.services import search_log as sl
from backend.services.alerts import check_alerts
from backend.services.favorites import (
    MAX_FAVORITES_PER_OWNER, FavoriteError, add_favorite, create_folder, favorite_histories, list_favorites, list_folders,
    remove_favorite, set_target_price,
)
from backend.services.price_refresh import refresh_favorites
from backend.services.profile import ProfileError, get_profile, update_profile

ANA, BRUNO = "ana@exemplo.pt", "bruno@exemplo.pt"

LEGACY_SQL = """
CREATE TABLE user_profile (id INTEGER NOT NULL PRIMARY KEY, name VARCHAR(100), country VARCHAR(2), currency VARCHAR(3),
  excluded_stores JSON, notification_prefs JSON, theme VARCHAR(10), created_at DATETIME, updated_at DATETIME);
CREATE TABLE products (id INTEGER NOT NULL PRIMARY KEY, store VARCHAR(50) NOT NULL, external_id VARCHAR(100) NOT NULL,
  title VARCHAR(500) NOT NULL, url TEXT NOT NULL, image_url TEXT, seller_name VARCHAR(200), seller_rating FLOAT, origin_country VARCHAR(2),
  condition VARCHAR(20) NOT NULL, warranty_months INTEGER, eu_support BOOLEAN, specs JSON NOT NULL, first_seen DATETIME NOT NULL,
  last_seen DATETIME NOT NULL, UNIQUE (store, external_id));
CREATE TABLE favorite_folders (id INTEGER NOT NULL PRIMARY KEY, name VARCHAR(100) NOT NULL UNIQUE, created_at DATETIME NOT NULL);
CREATE TABLE favorites (id INTEGER NOT NULL PRIMARY KEY, folder_id INTEGER NOT NULL REFERENCES favorite_folders (id) ON DELETE CASCADE,
  product_id INTEGER NOT NULL REFERENCES products (id) ON DELETE CASCADE, note TEXT, target_price FLOAT, created_at DATETIME NOT NULL,
  UNIQUE (folder_id, product_id));
INSERT INTO user_profile (id, name, country, currency, excluded_stores, notification_prefs, theme, created_at, updated_at)
  VALUES (1, 'Miguel', 'PT', 'EUR', '[]', '{}', 'dark', '2026-01-01', '2026-01-01');
INSERT INTO products VALUES (1, 'pcdiga', 'p1', 'SSD', 'https://x/1', NULL, NULL, NULL, NULL, 'new', NULL, NULL, '{}', '2026-01-01', '2026-01-01');
INSERT INTO favorite_folders VALUES (1, 'Geral', '2026-01-01'), (2, 'Build PC', '2026-01-01');
INSERT INTO favorites VALUES (1, 2, 1, 'nota', 50.0, '2026-01-01');
"""


def _engine(path=None):
    eng = create_engine(f"sqlite:///{path}" if path else "sqlite://", connect_args={"check_same_thread": False})

    @event.listens_for(eng, "connect")
    def _fk(dbapi, _):
        cur = dbapi.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()
    return eng


# ---------- migração de uma base antiga ----------
def test_migracao_preserva_dados_e_muda_a_restricao(tmp_path):
    path = tmp_path / "antiga.db"
    con = sqlite3.connect(path)
    con.executescript(LEGACY_SQL)
    con.close()
    eng = _engine(path)
    changed = ensure_schema(eng)
    assert "user_profile.owner" in changed and "favorite_folders.owner" in changed and any("UNIQUE(owner, name)" in c for c in changed)

    with Session(eng) as db:
        assert [(f.name, f.owner) for f in db.query(FavoriteFolder).order_by(FavoriteFolder.id)] == [("Geral", LOCAL_OWNER), ("Build PC", LOCAL_OWNER)]
        fav = db.query(Favorite).one()
        assert (fav.note, fav.target_price, fav.folder.name) == ("nota", 50.0, "Build PC")           # o favorito sobreviveu e aponta para a pasta certa
        assert get_profile(db).name == "Miguel"                                                          # perfil antigo passou a ser do "local"
        # agora o mesmo nome de pasta pode existir em donos diferentes
        db.add(FavoriteFolder(owner=ANA, name="Geral"))
        db.commit()
        db.add(FavoriteFolder(owner=ANA, name="Geral"))
        with pytest.raises(Exception):
            db.commit()                                                                                    # mas não repetido no mesmo dono
        db.rollback()
        # as chaves estrangeiras continuam a funcionar (apagar pasta apaga os seus favoritos)
        db.delete(db.query(FavoriteFolder).filter_by(owner=LOCAL_OWNER, name="Build PC").one())
        db.commit()
        assert db.query(Favorite).count() == 0 and db.query(Product).count() == 1


def test_migracao_e_repetivel_e_nao_mexe_em_bases_novas(tmp_path):
    path = tmp_path / "antiga.db"
    con = sqlite3.connect(path)
    con.executescript(LEGACY_SQL)
    con.close()
    eng = _engine(path)
    assert ensure_schema(eng) and ensure_schema(eng) == []
    fresh = _engine()
    ensure_schema(fresh)
    assert ensure_schema(fresh) == []
    assert not _folder_name_is_globally_unique(fresh)


def test_migracao_na_copia_da_base_real_se_existir():
    from pathlib import Path
    real = Path(__file__).resolve().parent.parent / "data" / "shopping_antes_multiutilizador.db"
    if not real.exists():
        pytest.skip("sem cópia da base real")
    tmp = real.parent / "_teste_migracao.db"
    shutil.copy2(real, tmp)
    try:
        eng = _engine(tmp)
        n_before = sqlite3.connect(real).execute("select count(*) from favorites").fetchone()[0]
        ensure_schema(eng)
        with Session(eng) as db:
            assert db.query(Favorite).count() == n_before
            assert all(f.owner == LOCAL_OWNER for f in db.query(FavoriteFolder))
        eng.dispose()
    finally:
        tmp.unlink(missing_ok=True)


# ---------- isolamento entre utilizadores ----------
@pytest.fixture
def db():
    eng = _engine()
    Base.metadata.create_all(eng)
    with Session(eng) as s:
        s.add_all([Product(store="pcdiga", external_id=f"p{i}", title=f"SSD {i}", url=f"https://x/{i}") for i in range(3)])
        s.commit()
        yield s


def test_pastas_e_favoritos_sao_de_cada_utilizador(db):
    add_favorite(db, "pcdiga", "p0", "Geral", owner=ANA)
    add_favorite(db, "pcdiga", "p1", "Geral", owner=BRUNO)             # mesmo nome de pasta, outro dono: permitido
    assert [f.name for f in list_folders(db, ANA)] == ["Geral"] and [f.name for f in list_folders(db, BRUNO)] == ["Geral"]
    assert [i.external_id for i in list_favorites(db, owner=ANA)] == ["p0"]
    assert [i.external_id for i in list_favorites(db, owner=BRUNO)] == ["p1"]
    assert list_favorites(db) == [] and list_folders(db) == []         # o dono "local" não vê nada deles


def test_nao_se_mexe_nos_favoritos_de_outro(db):
    fav = add_favorite(db, "pcdiga", "p0", "Geral", target_price=40, owner=ANA)
    with pytest.raises(FavoriteError, match="não encontrado"):
        set_target_price(db, fav.id, 10, owner=BRUNO)                   # tentativa de alterar o favorito da Ana
    assert remove_favorite(db, fav.id, owner=BRUNO) is False
    assert db.get(Favorite, fav.id).target_price == 40
    assert set_target_price(db, fav.id, 30, owner=ANA).target_price == 30 and remove_favorite(db, fav.id, owner=ANA) is True


def test_limites_por_utilizador(db):
    with pytest.raises(FavoriteError, match="100 caracteres"):
        create_folder(db, "x" * 101, ANA)
    with pytest.raises(FavoriteError, match="1000 caracteres"):
        add_favorite(db, "pcdiga", "p0", note="n" * 1001, owner=ANA)
    assert MAX_FAVORITES_PER_OWNER >= 100


def test_alertas_e_atualizacao_so_do_dono(db):
    now = datetime.now(timezone.utc)
    for ext, owner in (("p0", ANA), ("p1", BRUNO)):
        add_favorite(db, "pcdiga", ext, "Geral", target_price=100, owner=owner)
        prod = db.query(Product).filter_by(external_id=ext).one()
        db.add(PriceHistory(product_id=prod.id, price=50, total_cost=50, recorded_at=now))
    db.commit()
    assert {a.title for a in check_alerts(db, owner=ANA)} == {"SSD 0"}
    assert {a.title for a in check_alerts(db, owner=BRUNO)} == {"SSD 1"}
    assert {a.title for a in check_alerts(db, owner=None)} == {"SSD 0", "SSD 1"}       # None = tarefas de fundo
    assert check_alerts(db) == []                                                       # o dono "local" não tem favoritos
    asked = []
    refresh_favorites(db, fetch=lambda u, c: asked.append(u) or "<html></html>", store_cfgs={}, owner=ANA)
    assert asked == ["https://x/0"]


def test_historico_dos_favoritos_so_dos_ids_dados(db):
    fa = add_favorite(db, "pcdiga", "p0", owner=ANA)
    fb = add_favorite(db, "pcdiga", "p0", owner=BRUNO)                   # mesmo produto nos dois
    prod = db.query(Product).filter_by(external_id="p0").one()
    db.add(PriceHistory(product_id=prod.id, price=10, total_cost=10, recorded_at=datetime.now(timezone.utc)))
    db.commit()
    assert favorite_histories(db, [fa.id]) == {fa.id: [10]} and fb.id not in favorite_histories(db, [fa.id])


def test_perfis_separados(db):
    update_profile(db, owner=ANA, country="ES", name="Ana")
    update_profile(db, owner=BRUNO, country="FR")
    assert get_profile(db, ANA).country == "ES" and get_profile(db, BRUNO).country == "FR" and get_profile(db).country == "PT"
    assert get_profile(db, BRUNO).name == "bruno"                         # nome por defeito: parte local do email
    with pytest.raises(ProfileError):
        update_profile(db, owner=ANA, country="Portugal")


def test_pesquisas_recentes_por_dono_e_retencao(db):
    sl.log_search(db, "rtx 5060", 5, owner=ANA)
    sl.log_search(db, "elden ring", 3, owner=BRUNO)
    assert sl.recent_searches(db, owner=ANA) == ["rtx 5060"] and sl.recent_searches(db, owner=BRUNO) == ["elden ring"] and sl.recent_searches(db) == []
    assert sl.clear_searches(db, ANA) == 1 and sl.recent_searches(db, owner=BRUNO) == ["elden ring"]
    old = sl.SearchLog(owner=BRUNO, query="antiga", created_at=datetime.now(timezone.utc) - timedelta(days=100))
    db.add(old)
    db.commit()
    assert sl.purge_old(db, 0) == 0                                        # retenção desligada: não apaga
    assert sl.purge_old(db, 90) == 1 and sl.recent_searches(db, owner=BRUNO) == ["elden ring"]
