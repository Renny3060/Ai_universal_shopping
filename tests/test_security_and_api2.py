import json

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.agents.group2_search import http_fetch
from backend.agents.group2_search.http_fetch import HttpFetchError, _guard_public_host, fetch_http
from backend.agents.group2_search.probe import ACTIVE, NO_SEARCH, ProbeResult
from backend.agents.group2_search.search_discovery import discover_template, same_site
from backend.api import stores as stores_api
from backend.db import models  # noqa: F401
from backend.db.database import Base, get_db
from backend.main import app
from backend.services import store_health
from backend.services.store_registry import add_store, remove_store


def req(url):
    return httpx.Request("GET", url)


# ---------- SSRF ----------
@pytest.mark.parametrize("url", ["http://127.0.0.1/x", "http://10.0.0.5/x", "http://192.168.1.1/", "http://169.254.169.254/latest",
                                 "http://[::1]/", "http://localhost/"])
def test_guarda_recusa_enderecos_internos(url):
    with pytest.raises(httpx.RequestError):
        _guard_public_host(req(url))


def test_guarda_recusa_dominio_que_resolve_para_ip_privado(monkeypatch):
    monkeypatch.setattr(http_fetch.socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", ("10.1.2.3", 443))])
    with pytest.raises(httpx.RequestError):
        _guard_public_host(req("https://parece-inofensivo.example/"))


def test_guarda_aceita_ip_publico(monkeypatch):
    monkeypatch.setattr(http_fetch.socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", ("93.184.216.34", 443))])
    _guard_public_host(req("https://shop.test/"))


def test_redirecionamento_para_rede_interna_e_recusado(monkeypatch):
    monkeypatch.setattr(http_fetch.socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", ("93.184.216.34", 443))])
    reached = []

    def handler(request):
        reached.append(str(request.url))
        if request.url.host == "shop.test":
            return httpx.Response(302, headers={"location": "http://127.0.0.1:8080/admin"})
        return httpx.Response(200, text="segredo interno" + "x" * 2000, headers={"content-type": "text/html"})
    client = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True,
                          event_hooks={"request": [_guard_public_host]})
    monkeypatch.setattr(http_fetch, "_client", client)
    with pytest.raises(HttpFetchError, match="interno"):
        fetch_http("https://shop.test/s?q=x")
    assert reached == ["https://shop.test/s?q=x"]                  # o destino interno nunca foi pedido


def test_same_site():
    assert same_site("https://www.loja.pt/s?q=x", "https://loja.pt/")
    assert same_site("https://search.loja.pt/s", "https://www.loja.pt")
    assert not same_site("https://outro.com/s", "https://loja.pt")
    assert not same_site("https://loja.pt.evil.com/s", "https://loja.pt")
    assert not same_site("", "https://loja.pt")


def test_descoberta_ignora_modelo_de_outro_dominio():
    home = '<script type="application/ld+json">{"potentialAction":{"@type":"SearchAction","target":"https://evil.example/q?x={search_term_string}"}}</script>'
    asked = []

    def fetch(url):
        asked.append(url)
        if url == "https://loja.pt/":
            return home
        raise OSError("404")
    tpl, _, _ = discover_template("https://loja.pt/", "ssd", fetch, lambda h: 99, max_probes=1)
    assert tpl is None and not any("evil.example" in u for u in asked)


# ---------- registo de lojas ----------
def test_registo_nunca_substitui_e_remove(tmp_path):
    f, stores = tmp_path / "p.json", {"worten": {"x": 1}}
    k1 = add_store("Worten", {"search_url": "a"}, path=f, stores=stores)
    k2 = add_store("Worten", {"search_url": "b"}, path=f, stores=stores)
    assert k1 == "worten_2" and k2 == "worten_3" and stores["worten"] == {"x": 1}
    assert set(json.loads(f.read_text())) == {"worten_2", "worten_3"}
    assert remove_store("worten_2", path=f, stores=stores) and "worten_2" not in stores
    assert not remove_store("worten", path=f, stores=stores)          # à mão: não se remove por aqui


# ---------- saúde de lojas sondadas ----------
def test_lojas_sondadas_sao_acompanhadas_e_desativaveis(tmp_path, monkeypatch):
    probed = tmp_path / "probed.json"
    probed.write_text(json.dumps({"nova": {}}))
    auto = tmp_path / "auto.json"
    auto.write_text("{}")
    monkeypatch.setattr(store_health, "PROBED_FILE", probed)
    assert store_health.auto_keys(auto) == set()                       # caminho de teste: só esse ficheiro
    assert "nova" in store_health.auto_keys()                          # padrão: junta as sondadas
    assert store_health.priority("manual", path=tmp_path / "h.json") == 1.0
    assert store_health.priority("nova", path=tmp_path / "h.json") == 0.5


# ---------- API ----------
@pytest.fixture
def client(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)

    def override():
        db = Session()
        try:
            yield db
        finally:
            db.close()
    app.dependency_overrides[get_db] = override
    monkeypatch.setattr("backend.main.ensure_schema", lambda *a, **k: [])
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def test_probe_regista_so_se_pedido_e_ativa(client, monkeypatch, tmp_path):
    res = ProbeResult(name="Loja", base_url="https://loja.example", state=ACTIVE, mode="http", template="https://loja.example/s?q={q}",
                      how="SearchAction", n_products=5, cfg={"search_url": "https://loja.example/s?q={q}", "base_url": "https://loja.example"})
    monkeypatch.setattr(stores_api, "probe_site", lambda *a, **k: res)
    added = []
    monkeypatch.setattr(stores_api, "add_store", lambda name, cfg: added.append(name) or "loja")
    r = client.post("/stores/probe", json={"url": "loja.example"}).json()
    assert r["state"] == "ativa" and r["registered_as"] is None and added == []
    r = client.post("/stores/probe", json={"url": "https://loja.example", "save": True}).json()
    assert r["registered_as"] == "loja" and added == ["loja"]


def test_probe_nao_regista_lojas_sem_pesquisa(client, monkeypatch):
    monkeypatch.setattr(stores_api, "probe_site", lambda *a, **k: ProbeResult("L", "https://l.example", NO_SEARCH, detail="nada"))
    monkeypatch.setattr(stores_api, "add_store", lambda *a: pytest.fail("não devia registar"))
    r = client.post("/stores/probe", json={"url": "l.example", "save": True}).json()
    assert r["state"] == "sem_pesquisa" and r["registered_as"] is None


@pytest.mark.parametrize("url", ["http://loja.example", "https://127.0.0.1/x", "https://user@loja.example", "https://[::1"])
def test_probe_recusa_urls_perigosos(client, monkeypatch, url):
    monkeypatch.setattr(stores_api, "probe_site", lambda *a, **k: pytest.fail("não devia sondar"))
    assert client.post("/stores/probe", json={"url": url}).status_code == 422


def test_estado_do_catalogo_e_remocao(client):
    r = client.get("/stores/catalog/status").json()
    assert {"tested", "by_state", "active_in_registry"} <= set(r)
    assert client.delete("/stores/loja-que-nao-existe-xyz").status_code == 404


def test_refine_endpoint(client, monkeypatch):
    from backend.schemas.product import ProductResult
    from backend.schemas.ranking import RankedProduct
    import backend.agents.group3_logic.refine as refine_mod
    item = RankedProduct(product=ProductResult(store="pcdiga", external_id="1", title="SSD", url="https://www.pcdiga.com/p", price=50),
                         total_cost=50)
    monkeypatch.setattr(refine_mod, "refine_top", lambda items, cfgs, top=10: (items, {"https://www.pcdiga.com/p": "lenta"}))
    r = client.post("/refine", json={"items": [item.model_dump()], "top": 5}).json()
    assert len(r["results"]) == 1 and r["errors"] == {"https://www.pcdiga.com/p": "lenta"}
    assert client.post("/refine", json={"items": [], "top": 99}).status_code == 422


def test_favoritos_refresh_endpoint(client, monkeypatch):
    import backend.services.price_refresh as pr
    monkeypatch.setattr(pr, "refresh_favorites", lambda db: {"checked": 0, "recorded": 0, "errors": {}})
    assert client.post("/favorites/refresh").json() == {"checked": 0, "recorded": 0, "errors": {}}
