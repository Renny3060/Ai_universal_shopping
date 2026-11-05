"""A app completa em cada modo (local, produção sem login, produção com contas), num subprocesso e com uma base de dados
temporária. Mais lentos (carregam o Streamlit), mas são o único teste do que o utilizador realmente vê."""
import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session

from backend.db import models  # noqa: F401
from backend.db.database import Base
from backend.db.models import PriceHistory, Product
from backend.services.favorites import add_favorite

pytestmark = pytest.mark.slow

ROOT = Path(__file__).resolve().parent.parent
GOOD_SECRETS = Path(tempfile.mkdtemp()) / "secrets.toml"             # segredos de teste válidos (a app recusa os de exemplo)
GOOD_SECRETS.write_text(
    "[auth]\n"
    'redirect_uri = "https://exemplo.pt/app/oauth2callback"\n'
    'cookie_secret = "' + "k" * 48 + '"\n'
    'client_id = "abc"\n'
    'client_secret = "def"\n',
    encoding="utf-8")
RUNNER = ROOT / "tests" / "_app_runner.py"
ANA, BRUNO = "ana@exemplo.pt", "bruno@exemplo.pt"


def run_app(db_path: Path, **env) -> dict:
    full = {**os.environ, "DATABASE_URL": f"sqlite:///{db_path.as_posix()}", "PYTHONIOENCODING": "utf-8", "PYTHONPATH": str(ROOT),
            "AUTH_REQUIRED": "false", "ENVIRONMENT": "local", "API_KEY": "", "OPERATOR_NAME": "", "CONTACT_EMAIL": "",
            "SITE_BASE_URL": "", "ALLOWED_EMAILS": "", "SECRETS_FILE": str(GOOD_SECRETS), "TEST_USER_EMAIL": "", "TEST_USER_VERIFIED": "1"}
    full.update({k.upper(): str(v) for k, v in env.items()})
    p = subprocess.run([sys.executable, str(RUNNER)], capture_output=True, text=True, encoding="utf-8", env=full, timeout=170, cwd=str(ROOT))
    lines = [ln for ln in p.stdout.splitlines() if ln.startswith("RESULT:")]
    assert lines, f"sem resultado.\nstdout={p.stdout[-800:]}\nstderr={p.stderr[-1500:]}"
    return json.loads(lines[-1][len("RESULT:"):])


@pytest.fixture(scope="module")
def db_file(tmp_path_factory):
    path = tmp_path_factory.mktemp("appdb") / "t.db"
    eng = create_engine(f"sqlite:///{path.as_posix()}", connect_args={"check_same_thread": False})

    @event.listens_for(eng, "connect")
    def _fk(c, _):
        cur = c.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()
    from backend.db.init_db import ensure_schema
    ensure_schema(eng)
    with Session(eng) as s:
        for i, (owner, title) in enumerate([(ANA, "SSD Secreto da Ana"), (BRUNO, "Monitor do Bruno")]):
            prod = Product(store="pcdiga", external_id=f"p{i}", title=title, url=f"https://www.pcdiga.com/p{i}")
            s.add(prod)
            s.flush()
            s.add(PriceHistory(product_id=prod.id, price=50.0, total_cost=50.0, recorded_at=datetime.now(timezone.utc)))
            s.commit()
            add_favorite(s, "pcdiga", f"p{i}", "Geral", owner=owner)
    eng.dispose()
    return path


def test_modo_local_funciona_sem_login(db_file):
    r = run_app(db_file)
    assert r["exceptions"] == [] and r["text_areas"] >= 1 and "Pesquisar" in r["tabs"]
    assert not any("Entrar" in b for b in r["buttons"])


def test_producao_mal_configurada_recusa_arrancar(db_file):
    r = run_app(db_file, environment="production", auth_required="false")
    assert r["exceptions"] == [] and r["text_areas"] == 0                                  # nada da app é mostrado
    assert any("Configuração de produção incompleta" in e for e in r["errors"])
    assert "AUTH_REQUIRED" in r["markdown"] and "OPERATOR_NAME" in r["markdown"]


PROD = dict(environment="production", auth_required="true", api_key="k" * 32, operator_name="Ana Silva", contact_email="ana@exemplo.pt",
            site_base_url="https://exemplo.pt", respect_robots="true", scraper_user_agent="Teste/1.0 (+https://exemplo.pt)")


def test_sem_sessao_so_ve_o_ecra_de_entrada(db_file):
    r = run_app(db_file, **PROD)
    assert r["exceptions"] == [] and r["text_areas"] == 0 and r["tabs"] == []              # sem pesquisa, sem separadores, sem dados
    assert any("Entrar" in b for b in r["buttons"])
    assert "privacidade.html" in r["markdown"]                                              # páginas legais acessíveis antes do login
    assert "SSD Secreto" not in r["markdown"] and "Monitor do Bruno" not in r["markdown"]


def test_conta_nao_verificada_nao_entra(db_file):
    r = run_app(db_file, test_user_email=ANA, test_user_verified="0", **PROD)
    assert r["text_areas"] == 0 and r["tabs"] == [] and "SSD Secreto" not in r["markdown"]
    assert any("Terminar sessão" in b for b in r["buttons"])


def test_beta_fechado_recusa_quem_nao_foi_convidado(db_file):
    r = run_app(db_file, test_user_email=BRUNO, allowed_emails=ANA, **PROD)
    assert r["text_areas"] == 0 and "Monitor do Bruno" not in r["markdown"]
    ok = run_app(db_file, test_user_email=ANA, allowed_emails=ANA, **PROD)
    assert ok["text_areas"] >= 1 and ok["exceptions"] == []


def test_cada_conta_so_ve_os_seus_favoritos_na_interface_real(db_file):
    ana = run_app(db_file, test_user_email=ANA, **PROD)
    assert ana["exceptions"] == [] and ana["text_areas"] >= 1 and f"Sessão iniciada: {ANA}" in ana["sidebar_captions"]
    assert "SSD Secreto da Ana" in ana["markdown"] and "Monitor do Bruno" not in ana["markdown"]
    bruno = run_app(db_file, test_user_email=BRUNO, **PROD)
    assert "Monitor do Bruno" in bruno["markdown"] and "SSD Secreto da Ana" not in bruno["markdown"]
    local = run_app(db_file)                                                                 # o modo local também não vê contas alheias
    assert "SSD Secreto da Ana" not in local["markdown"] and "Monitor do Bruno" not in local["markdown"]


def test_cada_conta_tem_o_seu_perfil_na_base_de_dados(db_file):
    import sqlite3
    run_app(db_file, test_user_email=ANA, **PROD)
    owners = {r[0] for r in sqlite3.connect(db_file).execute("select owner from user_profile")}
    assert ANA in owners


def test_rodape_legal_na_app_autenticada(db_file):
    r = run_app(db_file, test_user_email=ANA, **PROD)
    assert "termos.html" in r["markdown"] and "cookies.html" in r["markdown"] and "mailto:ana@exemplo.pt" in r["markdown"]


# ---------- língua, país e moeda ----------
def test_a_app_muda_de_lingua(db_file):
    pt = run_app(db_file, test_lang="pt")
    en = run_app(db_file, test_lang="en")
    es = run_app(db_file, test_lang="es")
    assert pt["tabs"] == ["Pesquisar", "Maiores lojas", "Favoritos"] and pt["headers"] == ["Perfil"]
    assert en["tabs"] == ["Search", "Top stores", "Favourites"] and en["headers"] == ["Profile"] and "Language" in en["sidebar_selectboxes"]
    assert es["tabs"] == ["Buscar", "Mayores tiendas", "Favoritos"] and "Idioma" in es["sidebar_selectboxes"]
    for r in (pt, en, es):
        assert r["exceptions"] == [], r["exceptions"]
    assert "Compra ao preço certo" in pt["markdown"] and "Buy at the right price" in en["markdown"] and "Compra al precio justo" in es["markdown"]


def test_a_lingua_vem_do_browser_quando_nao_ha_escolha(db_file):
    r = run_app(db_file)                                  # sem TEST_LANG: sem browser real, cai para português
    assert r["tabs"][0] == "Pesquisar"


def test_ecra_de_entrada_traduzido(db_file):
    en = run_app(db_file, test_lang="en", **PROD)
    assert any("Sign in" in b for b in en["buttons"]) and en["exceptions"] == [] and "Privacy" in en["markdown"] and "Terms of use" in en["markdown"]
    es = run_app(db_file, test_lang="es", **PROD)
    assert any("Entrar" in b for b in es["buttons"]) and "Privacidad" in es["markdown"]


def test_pais_e_moeda_do_perfil_aparecem_na_barra_lateral(db_file):
    r = run_app(db_file, test_lang="en", test_user_email=ANA, test_country="US", test_currency="USD", **PROD)
    assert r["exceptions"] == []
    assert any("United States" in c for c in r["sidebar_captions"] + [r["sidebar_markdown"]]) or "United States" in r["page_text"]
    assert "USD" in r["page_text"] or "USD" in r["sidebar_markdown"]
    pt = run_app(db_file, test_lang="pt", test_user_email=ANA, test_country="US", test_currency="USD", **PROD)
    assert "Estados Unidos" in pt["page_text"] or "Estados Unidos" in pt["sidebar_markdown"]
    assert pt["exceptions"] == []


def test_favoritos_na_moeda_do_perfil(db_file):
    """A Ana tem um favorito a 50 €: em dólares o cartão mostra o valor convertido, não os euros."""
    r = run_app(db_file, test_lang="en", test_user_email=ANA, test_country="US", test_currency="USD", **PROD)
    assert "$" in r["markdown"] and "SSD Secreto da Ana" in r["markdown"]
