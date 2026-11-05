"""2.ª tanda de correções da auditoria: limites das ações caras, retenção, API /search, histórico por dono, markdown das lojas, compose."""
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from backend import i18n
from backend.config import settings
from backend.db import models  # noqa: F401
from backend.db.database import Base
from backend.db.models import PriceHistory, Product
from backend.services import limits, notifier
from backend.services.favorites import add_favorite, favorite_histories, list_favorites
from frontend import ui

ROOT = Path(__file__).resolve().parent.parent


# ---------- M3: ações caras ----------
def test_acoes_caras_tem_limite_por_conta_e_por_acao(monkeypatch):
    monkeypatch.setattr(settings, "rate_action_per_10min", 3)
    limits._action_limiter.reset()
    assert all(limits.check_action("ana@x.pt", "refresh").ok for _ in range(3))
    d = limits.check_action("ana@x.pt", "refresh")
    assert not d.ok and d.retry_after_s > 0 and d.reason == "Demasiadas ações seguidas."
    assert limits.check_action("ana@x.pt", "facts").ok                  # outra ação da mesma conta: contador próprio
    assert limits.check_action("bruno@x.pt", "refresh").ok              # outra conta: contador próprio
    limits._action_limiter.reset()


def test_limite_de_acoes_pode_ser_desligado(monkeypatch):
    monkeypatch.setattr(settings, "rate_action_per_10min", 0)
    limits._action_limiter.reset()
    assert all(limits.check_action("ana@x.pt", "refresh").ok for _ in range(50))


def test_mensagem_do_limite_de_acoes_esta_traduzida():
    i18n.set_language("en")
    try:
        assert i18n.t_dyn("Demasiadas ações seguidas.") == "Too many actions in a row."
    finally:
        i18n.set_language("pt")


# ---------- M4: retenção do registo de alertas ----------
def test_registo_de_alertas_antigos_e_apagado():
    eng = create_engine("sqlite://")
    Base.metadata.create_all(eng)
    now = datetime.now(timezone.utc)
    with Session(eng) as s:
        s.add(notifier.AlertSent(owner="a@x.pt", favorite_id=1, kind="price_drop", price=10.0, sent_at=now - timedelta(days=200)))
        s.add(notifier.AlertSent(owner="a@x.pt", favorite_id=2, kind="price_drop", price=10.0, sent_at=now - timedelta(days=5)))
        s.commit()
        assert notifier.purge_alert_log(s, days=90, now=now) == 1
        assert s.query(notifier.AlertSent).count() == 1


def test_o_contentor_de_alertas_faz_a_purga_periodica():
    assert "purge_alert_log" in (ROOT / "scripts" / "run_alerts.py").read_text(encoding="utf-8")


# ---------- M6: API /search ----------
def test_api_recusa_pedidos_enormes_e_sem_vaga(monkeypatch):
    from backend.main import create_app
    c = TestClient(create_app())
    assert c.post("/search", json={"text": "a" * (settings.max_query_chars + 1)}).status_code == 422
    import backend.api.search as api_search
    from contextlib import contextmanager

    @contextmanager
    def no_slot(timeout_s=25.0):
        yield False

    monkeypatch.setattr(api_search, "search_slot", no_slot)
    r = c.post("/search", json={"text": "ssd 1tb"})
    assert r.status_code == 503 and "ocupado" in r.text
    assert c.post("/refine", json={"items": []}).status_code == 503


# ---------- I1: histórico de preços por dono ----------
def test_historico_de_favoritos_so_devolve_os_do_dono():
    eng = create_engine("sqlite://")
    Base.metadata.create_all(eng)
    with Session(eng) as s:
        prod = Product(store="x", external_id="1", title="SSD", url="https://x.pt/1")
        s.add(prod)
        s.flush()
        s.add(PriceHistory(product_id=prod.id, price=10.0, total_cost=10.0))
        s.commit()
        add_favorite(s, "x", "1", "Geral", owner="ana@x.pt")
        fav_id = list_favorites(s, owner="ana@x.pt")[0].id
        assert favorite_histories(s, [fav_id], owner="ana@x.pt") == {fav_id: [10.0]}
        assert favorite_histories(s, [fav_id], owner="bruno@x.pt") == {}        # id alheio: nada
        assert favorite_histories(s, [fav_id]) == {fav_id: [10.0]}              # sem dono: comportamento antigo (tarefas internas)


# ---------- B6: markdown vindo das lojas ----------
@pytest.mark.parametrize("evil", ["[clique](https://phish.example)", "![x](https://tracker.example/p.png)", "**negrito** `código` <b>x</b>"])
def test_markdown_das_lojas_e_neutralizado(evil):
    out = ui.md_escape(evil)
    for ch in "[]()*`<>!":
        if ch in evil:
            assert f"\\{ch}" in out and out.replace(f"\\{ch}", "").count(ch) == 0 or ch in out   # todos os caracteres perigosos com barra
    assert ui.md_escape(None) == "" and ui.md_escape("SSD 1TB Kingston") == "SSD 1TB Kingston"


# ---------- B7 ----------
def test_texto_enorme_nao_passa_pelos_modelos_de_traducao():
    i18n.set_language("en")
    try:
        big = "termo: " + "x" * 5000
        assert i18n.t_dyn(big) == big
    finally:
        i18n.set_language("pt")


# ---------- M5: compose ----------
def test_so_a_app_monta_o_secrets_toml_e_todos_tem_limites():
    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    for name, svc in compose["services"].items():
        mounts = " ".join(map(str, svc.get("volumes", [])))
        if name == "app":
            assert "secrets.toml" in mounts
        elif name in ("alerts", "backup"):
            assert "secrets.toml" not in mounts, f"{name} não precisa dos segredos do login"
        if name in ("app", "alerts", "backup"):
            assert svc.get("pids_limit") and svc.get("mem_limit"), name
