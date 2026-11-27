"""4.ª ronda: limites de tamanho nos corpos da API, ações caras sob o limite de pesquisas, Caddy e compose."""
import re
from pathlib import Path

import pytest
import yaml

from backend.services import limits
from tests.test_api_hardening import make_client

ROOT = Path(__file__).resolve().parent.parent


def _client(monkeypatch):
    return make_client(monkeypatch, environment="local", api_key="")


def test_compare_recusa_listas_enormes(monkeypatch):
    c = _client(monkeypatch)
    r = c.post("/compare", json={"items": [{}] * 500})
    assert r.status_code == 422
    assert any("too_long" in str(e.get("type")) for e in r.json()["detail"])


def test_refine_recusa_listas_enormes(monkeypatch):
    r = _client(monkeypatch).post("/refine", json={"items": [{}] * 1000})
    assert r.status_code == 422
    assert any("too_long" in str(e.get("type")) for e in r.json()["detail"])


def test_url_gigante_e_recusado_no_security_check(monkeypatch):
    r = _client(monkeypatch).post("/security/check", json={"url": "https://a.pt/" + "x" * 5000, "live": False})
    assert r.status_code == 422


def test_probe_recusa_campos_gigantes(monkeypatch):
    c = _client(monkeypatch)
    assert c.post("/stores/probe", json={"url": "https://a.pt", "name": "n" * 500}).status_code == 422
    assert c.post("/stores/probe", json={"url": "https://a.pt", "term": "t" * 500}).status_code == 422


def test_favoritos_recusam_nan_e_textos_gigantes(monkeypatch):
    c = _client(monkeypatch)
    raw = '{"store":"x","external_id":"1","target_price":NaN}'
    assert c.post("/favorites", content=raw, headers={"content-type": "application/json"}).status_code == 422
    assert c.post("/favorites", json={"store": "x", "external_id": "1", "note": "n" * 5000}).status_code == 422
    assert c.post("/favorites/folders", json={"name": "p" * 1000}).status_code == 422
    assert c.patch("/favorites/1/target", content='{"target_price": Infinity}',
                   headers={"content-type": "application/json"}).status_code == 422


class _Busy:
    def __enter__(self):
        return False

    def __exit__(self, *a):
        return False


def test_probe_e_refresh_respeitam_o_limite_de_pesquisas(monkeypatch):
    from backend.api import favorites, stores
    monkeypatch.setattr(stores, "search_slot", lambda *a, **k: _Busy())
    monkeypatch.setattr(limits, "search_slot", lambda *a, **k: _Busy())
    monkeypatch.setattr(stores, "check_site", lambda *a, **k: type("C", (), {"ok": True, "problems": []})())
    c = _client(monkeypatch)
    assert c.post("/stores/probe", json={"url": "https://loja-exemplo.pt"}).status_code == 503
    assert c.post("/favorites/refresh").status_code == 503


def test_caddy_limita_o_corpo_dos_pedidos():
    assert re.search(r"request_body\s*\{\s*max_size\s+\d+MB", (ROOT / "Caddyfile").read_text(encoding="utf-8"))


def test_caddy_no_compose_sem_capacidades_a_mais():
    svc = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))["services"]["caddy"]
    assert svc["cap_drop"] == ["ALL"] and svc["cap_add"] == ["NET_BIND_SERVICE"]
    assert svc.get("mem_limit") and svc.get("pids_limit")


def test_ci_audita_dependencias_e_verifica_a_imagem():
    ci = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    text = str(ci)
    assert "pip-audit" in text and "concurrency" in ci and "secrets.toml" in text


def test_dockerignore_exclui_chaves_e_pastas_de_ferramentas():
    d = (ROOT / ".dockerignore").read_text(encoding="utf-8").split()
    for item in ("*.key", ".claude", "graphify-out"):
        assert item in d, item
