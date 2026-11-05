import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend import main
from backend.db import models  # noqa: F401
from backend.db.database import Base, get_db
from backend.services import limits

KEY = "k" * 32


@pytest.fixture(autouse=True)
def _limpa(monkeypatch):
    limits._api_limiter.reset()
    monkeypatch.setattr(main, "ensure_schema", lambda *a, **k: [])
    yield
    limits._api_limiter.reset()


def make_client(monkeypatch, **cfg):
    for k, v in cfg.items():
        monkeypatch.setattr(main.settings, k, v)
    app = main.create_app()
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=eng)
    Session = sessionmaker(bind=eng)

    def override():
        db = Session()
        try:
            yield db
        finally:
            db.close()
    app.dependency_overrides[get_db] = override
    return TestClient(app)


# ---------- chave de API ----------
def test_em_local_sem_chave_a_api_esta_aberta(monkeypatch):
    with make_client(monkeypatch, api_key="", environment="local") as c:
        assert c.get("/profile").status_code == 200


def test_com_chave_recusa_sem_ela_ou_errada_e_aceita_a_certa(monkeypatch):
    with make_client(monkeypatch, api_key=KEY) as c:
        r = c.get("/profile")
        assert r.status_code == 401 and r.headers["www-authenticate"] == "ApiKey"
        assert c.get("/profile", headers={"X-API-Key": "errada"}).status_code == 401
        assert c.get("/profile", headers={"X-API-Key": KEY[:-1]}).status_code == 401                   # quase certa
        assert c.get("/profile", headers={"X-API-Key": KEY + "x"}).status_code == 401
        assert c.get("/profile", headers={"X-API-Key": KEY}).status_code == 200


@pytest.mark.parametrize("method,path", [("get", "/stores"), ("get", "/favorites"), ("get", "/favorites/alerts/all"), ("get", "/sort-options"),
                                         ("post", "/search"), ("post", "/compare"), ("post", "/refine"), ("post", "/security/check"),
                                         ("post", "/stores/probe"), ("post", "/favorites/refresh"), ("delete", "/stores/qualquer")])
def test_todas_as_rotas_sensiveis_exigem_a_chave(monkeypatch, method, path):
    with make_client(monkeypatch, api_key=KEY) as c:
        assert getattr(c, method)(path).status_code == 401


def test_health_e_publico(monkeypatch):
    with make_client(monkeypatch, api_key=KEY) as c:
        assert c.get("/health").json() == {"status": "ok"}


def test_chave_vazia_no_cabecalho_nao_passa(monkeypatch):
    with make_client(monkeypatch, api_key=KEY) as c:
        assert c.get("/profile", headers={"X-API-Key": ""}).status_code == 401


# ---------- produção ----------
def test_producao_sem_chave_nao_arranca(monkeypatch):
    monkeypatch.setattr(main.settings, "environment", "production")
    monkeypatch.setattr(main.settings, "api_key", "")
    monkeypatch.setattr(main.settings, "api_enabled", True)
    with pytest.raises(RuntimeError, match="API_KEY"):
        with TestClient(main.create_app()):
            pass


def test_producao_esconde_a_documentacao(monkeypatch):
    with make_client(monkeypatch, environment="production", api_key=KEY, auth_required=True) as c:
        for path in ("/docs", "/redoc", "/openapi.json"):
            assert c.get(path).status_code == 404
        assert c.get("/profile", headers={"X-API-Key": KEY}).status_code == 200


def test_em_local_a_documentacao_existe(monkeypatch):
    with make_client(monkeypatch, environment="local", api_key="") as c:
        assert c.get("/docs").status_code == 200


def test_api_desligada_so_tem_health(monkeypatch):
    with make_client(monkeypatch, environment="production", api_enabled=False, api_key="") as c:
        assert c.get("/health").status_code == 200
        assert c.get("/profile").status_code == 404 and c.post("/search", json={"text": "x"}).status_code == 404


def test_producao_nao_aceita_origens_de_browsers(monkeypatch):
    with make_client(monkeypatch, environment="production", api_key=KEY) as c:
        r = c.get("/health", headers={"Origin": "https://evil.example"})
        assert "access-control-allow-origin" not in r.headers


# ---------- limite por IP e cabeçalhos ----------
def test_limite_de_pedidos_por_ip(monkeypatch):
    with make_client(monkeypatch, api_key="", api_rate_per_min=3) as c:
        assert [c.get("/profile").status_code for _ in range(3)] == [200, 200, 200]
        r = c.get("/profile")
        assert r.status_code == 429 and int(r.headers["retry-after"]) >= 1
        assert c.get("/health").status_code == 200                                     # o health nunca é limitado (monitorização)


def test_x_forwarded_for_so_conta_atras_de_proxy(monkeypatch):
    with make_client(monkeypatch, api_key="", api_rate_per_min=2, trust_proxy=False) as c:
        codes = [c.get("/profile", headers={"X-Forwarded-For": f"9.9.9.{i}"}).status_code for i in range(4)]
        assert codes == [200, 200, 429, 429]                                           # cabeçalho falsificado não contorna o limite
    limits._api_limiter.reset()
    with make_client(monkeypatch, api_key="", api_rate_per_min=2, trust_proxy=True) as c:
        codes = [c.get("/profile", headers={"X-Forwarded-For": f"9.9.9.{i}"}).status_code for i in range(4)]
        assert codes == [200, 200, 200, 200]                                           # atrás de proxy, cada IP real tem o seu limite
        assert c.get("/profile", headers={"X-Forwarded-For": "9.9.9.0, 10.0.0.1"}).status_code == 200


def test_cabecalhos_de_seguranca(monkeypatch):
    with make_client(monkeypatch, api_key="") as c:
        h = c.get("/profile").headers
        assert h["x-content-type-options"] == "nosniff" and h["x-frame-options"] == "DENY"
        assert h["referrer-policy"] == "no-referrer" and h["cache-control"] == "no-store"
        assert "x-frame-options" in c.get("/health").headers


def test_resposta_429_tambem_leva_cabecalhos(monkeypatch):
    with make_client(monkeypatch, api_key="", api_rate_per_min=1) as c:
        c.get("/profile")
        r = c.get("/profile")
        assert r.status_code == 429 and r.headers["x-content-type-options"] == "nosniff"


def test_dns_rebinding_host_estranho_e_recusado():
    from fastapi.testclient import TestClient
    from backend.main import create_app
    c = TestClient(create_app())
    assert c.get("/health").status_code == 200                                          # host normal (testserver/localhost)
    assert c.get("/health", headers={"Host": "evil.example"}).status_code == 400
    assert c.get("/health", headers={"Host": "127.0.0.1:8000"}).status_code == 200
