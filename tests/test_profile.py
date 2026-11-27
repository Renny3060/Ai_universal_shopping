import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import Session

from backend.db import models  # noqa: F401
from backend.db.database import Base
from backend.db.init_db import ensure_schema
from backend.services.profile import ProfileData, ProfileError, get_profile, save_profile, update_profile


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(bind=engine)
    with Session(engine) as session:
        yield session


def test_perfil_por_defeito_e_criado_se_nao_existe(db):
    p = get_profile(db)
    assert (p.country, p.currency, p.theme) == ("PT", "EUR", "dark")


def test_update_parcial_e_prefs_fundem(db):
    update_profile(db, postal_code="4000-001", prefs={"max_delivery_days": 5})
    p = update_profile(db, prefs={"min_warranty_months": 24, "regions": ["pt", "eu"]})
    assert p.postal_code == "4000-001"
    assert p.prefs.max_delivery_days == 5          # não foi perdido pela segunda atualização
    assert p.prefs.min_warranty_months == 24
    assert p.prefs.regions == ["PT", "EU"]
    assert get_profile(db) == p                    # ficou gravado


def test_validacoes(db):
    for bad in [{"country": "Portugal"}, {"currency": "E"}, {"theme": "azul"},
                {"postal_code": "!!"}, {"prefs": {"regions": ["MARTE"]}},
                {"prefs": {"preferred_conditions": ["roto"]}}, {"prefs": {"max_delivery_days": -1}},
                {"prefs": {"default_max_budget": 0}}, {"name": "  "}, {"inexistente": 1}]:
        with pytest.raises(ProfileError):
            update_profile(db, **bad)


def test_excluded_stores_normalizadas(db):
    p = update_profile(db, excluded_stores=["worten", " amazon ", "worten", ""])
    assert p.excluded_stores == ["amazon", "worten"]


def test_preferencias_corrompidas_voltam_ao_padrao(db):
    save_profile(db, ProfileData())
    row = db.query(models.UserProfile).first()
    row.preferences = {"regions": ["MARTE"]}
    db.commit()
    assert get_profile(db).prefs.regions == []


def test_migracao_acrescenta_colunas_a_bd_antiga():
    engine = create_engine("sqlite://")
    with engine.begin() as c:
        c.execute(text("CREATE TABLE user_profile (id INTEGER PRIMARY KEY, name VARCHAR(100), "
                       "country VARCHAR(2), currency VARCHAR(3), excluded_stores JSON, "
                       "notification_prefs JSON, theme VARCHAR(10), created_at DATETIME, updated_at DATETIME)"))
        c.execute(text("INSERT INTO user_profile (id, name, country, currency) VALUES (1, 'Ana', 'PT', 'EUR')"))
    added = ensure_schema(engine)
    assert set(added) == {"user_profile.postal_code", "user_profile.preferences", "user_profile.owner"}
    assert ensure_schema(engine) == []             # repetir é seguro
    cols = {c["name"] for c in inspect(engine).get_columns("user_profile")}
    assert {"postal_code", "preferences"} <= cols
    with engine.connect() as c:
        assert c.execute(text("SELECT name FROM user_profile")).scalar() == "Ana"   # dados mantidos


def test_auth_sub_nao_pode_ser_apagado_nem_alterado_pelo_cliente(db):
    from backend.services.profile import ProfileData, check_subject, save_profile
    assert check_subject(db, "a@x.pt", "iss|123")
    save_profile(db, ProfileData(), "a@x.pt")                       # um PUT com perfil construído de raiz (auth_sub vazio)
    assert check_subject(db, "a@x.pt", "iss|123")
    assert not check_subject(db, "a@x.pt", "iss|outro")             # a ligação à conta mantém-se
    update_profile(db, owner="a@x.pt", prefs={"auth_sub": "iss|outro", "max_delivery_days": 3})
    assert not check_subject(db, "a@x.pt", "iss|outro")
    assert get_profile(db, "a@x.pt").prefs.max_delivery_days == 3


def test_orcamento_nan_ou_infinito_e_recusado(db):
    for bad in (float("nan"), float("inf")):
        with pytest.raises(ProfileError):
            update_profile(db, prefs={"default_max_budget": bad})


def test_perfil_criado_em_paralelo_usa_o_existente(db, monkeypatch):
    from backend.db.models import UserProfile
    from backend.services import profile as prof
    db.add(UserProfile(owner="b@x.pt", name="b"))
    db.commit()
    real = db.query
    calls = {"n": 0}

    class Empty:
        def filter(self, *a, **k): return self
        def first(self): return None

    def query(*a, **k):
        calls["n"] += 1
        return Empty() if calls["n"] == 1 else real(*a, **k)       # o 1.º SELECT não vê a linha criada "ao mesmo tempo"
    monkeypatch.setattr(db, "query", query)
    row = prof._row(db, "b@x.pt")
    assert row.owner == "b@x.pt" and row.name == "b"
