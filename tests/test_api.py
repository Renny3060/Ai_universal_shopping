import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.api import search as search_api
from backend.db import models  # noqa: F401
from backend.db.database import Base, get_db
from backend.db.models import Product
from backend.main import app
from backend.schemas.product import ProductResult
from backend.schemas.ranking import RankedProduct, RejectedProduct
from backend.services.search_service import SearchOutcome


@pytest.fixture
def client(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)
    with Session() as s:
        s.add(Product(store="pcdiga", external_id="p1", title="Placa A", url="https://www.pcdiga.com/a"))
        s.commit()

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


def ranked(store="pcdiga", price=100.0, score=50.0):
    p = ProductResult(store=store, external_id=f"{store}{price}", title="SSD 1TB", url=f"https://www.{store}.com/x", price=price)
    return RankedProduct(product=p, total_cost=price, score=score, shipping=0.0, store_region="PT",
                         delivery_days=3, warranty_months=36, vendor_risk="low")


def test_health(client):
    assert client.get("/health").json() == {"status": "ok"}


def test_perfil_ler_atualizar_e_validar(client):
    assert client.get("/profile").json()["country"] == "PT"
    r = client.patch("/profile", json={"postal_code": "4000-001", "prefs": {"max_delivery_days": 5}})
    assert r.status_code == 200 and r.json()["prefs"]["max_delivery_days"] == 5
    assert client.get("/profile").json()["postal_code"] == "4000-001"
    assert client.patch("/profile", json={"country": "Portugal"}).status_code == 422
    assert client.patch("/profile", json={"naoexiste": 1}).status_code == 422
    put = client.put("/profile", json={"name": "Ana", "country": "es"})
    assert put.status_code == 200 and put.json()["country"] == "ES"
    assert client.put("/profile", json={"theme": "azul"}).status_code == 422


def test_lojas_filtros_de_regiao(client):
    allr = client.get("/stores").json()
    assert allr["total"] == len(allr["stores"]) > 0
    es = client.get("/stores", params={"region": "EU"}).json()
    assert all(s["region"] in ("PT", "EU") for s in es["stores"])
    assert client.get("/stores", params={"vertical": "nao-existe"}).json()["total"] == 0


def test_favoritos_fluxo_completo(client):
    assert client.post("/favorites", json={"store": "pcdiga", "external_id": "nao-existe"}).status_code == 422
    r = client.post("/favorites", json={"store": "pcdiga", "external_id": "p1", "folder": "Build PC", "target_price": 300})
    assert r.status_code == 201
    fid = r.json()["id"]
    assert [f["name"] for f in client.get("/favorites/folders").json()] == ["Build PC"]
    assert client.get("/favorites", params={"folder": "Build PC"}).json()[0]["target_price"] == 300
    assert client.patch(f"/favorites/{fid}/target", json={"target_price": -1}).status_code == 422
    assert client.patch("/favorites/999/target", json={"target_price": 10}).status_code == 404
    assert client.patch(f"/favorites/{fid}/target", json={"target_price": None}).json()["target_price"] is None
    assert client.get("/favorites/alerts/all").status_code == 200
    assert client.delete(f"/favorites/{fid}").status_code == 204
    assert client.delete(f"/favorites/{fid}").status_code == 404
    assert client.post("/favorites/folders", json={"name": "  "}).status_code == 422
    assert client.post("/favorites/folders", json={"name": "Casa"}).status_code == 201


def test_pesquisa_aplica_filtros_e_ordenacao(client, monkeypatch):
    seen = {}

    def fake(text, **kw):
        seen.update(kw, text=text)
        items = [ranked("pcdiga", 100, 80), ranked("globaldata", 60, 40), ranked("worten", 90, 70)]
        rej = [RejectedProduct(product=items[0].product, reason="acessório")]
        return SearchOutcome(term="ssd", wanted_category="ssd", vertical="tech", max_budget=None,
                             ranked=items, rejected=rej, errors={"x": "lento"}, llm_failed=False)

    monkeypatch.setattr(search_api, "run_search", fake)
    client.patch("/profile", json={"country": "ES", "excluded_stores": ["olx"], "prefs": {"regions": ["EU"]}})
    r = client.post("/search", json={"text": "ssd 1tb", "sort": "cheapest", "filters": {"max_total": 95}})
    assert r.status_code == 200
    body = r.json()
    assert [x["product"]["store"] for x in body["results"]] == ["globaldata", "worten"]
    assert body["total_before_filters"] == 3 and len(body["rows"]) == 2
    assert body["rejected"][0]["Motivo"] == "acessório" and body["errors"] == {"x": "lento"}
    assert seen["user_country"] == "ES" and seen["excluded"] == ["olx"] and seen["regions"] == ["EU"]
    # regiões do pedido mandam sobre as do perfil
    client.post("/search", json={"text": "ssd", "regions": ["US"]})
    assert seen["regions"] == ["US"]


def test_pesquisa_validacoes(client, monkeypatch):
    assert client.post("/search", json={"text": ""}).status_code == 422
    assert client.post("/search", json={"text": "x", "sort": "magia"}).status_code == 422

    def empty(text, **kw):
        raise ValueError("O pedido está vazio.")
    monkeypatch.setattr(search_api, "run_search", empty)
    assert client.post("/search", json={"text": "   "}).status_code == 422


def test_comparar(client):
    items = [ranked("a", 50, 30).model_dump(), ranked("b", 80, 90).model_dump()]
    r = client.post("/compare", json={"items": items})
    assert r.status_code == 200 and "Mais barata" in r.json()["verdict"]
    assert client.post("/compare", json={"items": items[:1]}).status_code == 422


def test_seguranca_check_sem_rede(client):
    r = client.post("/security/check", json={"url": "http://www.pcdiga.com/x", "store": "pcdiga", "live": False})
    assert r.status_code == 200 and r.json()["level"] == "block"
    ok = client.post("/security/check", json={"url": "https://www.pcdiga.com/x", "store": "pcdiga", "live": False})
    assert ok.json()["ok"] is True


def test_seguranca_pre_encomenda(client):
    r = client.post("/security/pre-order", json={"item": ranked("pcdiga").model_dump(), "live": False})
    assert r.status_code == 200 and r.json()["ok"] is True
