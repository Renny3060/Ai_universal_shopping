"""Identidade visual (logótipo, ícone) e arranque local (iniciar.bat, atalho, endereço próprio)."""
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
from PIL import Image

from frontend import ui

ROOT = Path(__file__).resolve().parent.parent
BRAND = ROOT / "frontend" / "static" / "brand"


def test_svgs_sao_validos_e_acessiveis():
    for name in ("logo-mark.svg", "logo.svg"):
        root = ET.fromstring((BRAND / name).read_text(encoding="utf-8"))
        assert root.tag.endswith("svg") and root.get("viewBox") and root.get("aria-label") == "Universal Shopping"


def test_icone_windows_tem_os_tamanhos_necessarios():
    with Image.open(BRAND / "universal-shopping.ico") as ico:
        assert {(16, 16), (32, 32), (48, 48), (256, 256)} <= set(ico.info.get("sizes", ico.ico.sizes()))


@pytest.mark.parametrize("size", [32, 64, 192, 256, 512])
def test_pngs_com_o_tamanho_certo_e_transparencia(size):
    with Image.open(BRAND / f"logo-{size}.png") as im:
        assert im.size == (size, size) and im.mode == "RGBA" and im.getpixel((0, 0))[3] == 0       # cantos arredondados transparentes


def test_a_app_mostra_o_logotipo_e_usa_o_como_icone():
    assert 'class="uas-logo"' in ui.top_html(5) and "data:image/svg+xml;base64," in ui.top_html(5)
    app = (ROOT / "frontend" / "app.py").read_text(encoding="utf-8")
    assert "logo-64.png" in app and "🛒" not in app.split("set_page_config", 1)[1].split(")", 1)[0]


def test_o_site_publico_inclui_logotipo_e_favicon(tmp_path):
    from scripts.build_site import build
    out = tmp_path / "dist"
    build({"OPERATOR_NAME": "Ana", "CONTACT_EMAIL": "a@b.pt", "HOSTING_PROVIDER": "H", "SITE_BASE_URL": "https://x.pt"}, draft=True, dist=out)
    for f in ("assets/logo-mark.svg", "assets/universal-shopping.ico", "assets/logo-192.png"):
        assert (out / f).exists(), f
    for page in ("index.html", "termos.html", "privacidade.html", "cookies.html", "404.html"):
        html = (out / page).read_text(encoding="utf-8")
        assert 'rel="icon"' in html and "/assets/logo-mark.svg" in html, page


# ---------- arranque local ----------
def test_iniciar_bat_e_completo():
    bat = (ROOT / "iniciar.bat").read_bytes()
    assert b"\r\n" in bat                                                      # um .bat precisa de fins de linha do Windows
    text = bat.decode("utf-8")
    for piece in ("universalshopping.localhost", r"venv\Scripts\python.exe", "pip install -r requirements.txt", "playwright install chromium",
                  "porta.ps1", "--server.address 127.0.0.1", "--host 127.0.0.1", "--no-proxy-headers", "/_stcore/health", "start \"\" \"%URL%\""):
        assert piece in text, piece


def test_porta_ps1_e_parar_bat_cobrem_as_duas_portas():
    ps = (ROOT / "scripts" / "porta.ps1").read_text(encoding="utf-8")
    assert "80, 8502" in ps and "ATIVO" in ps and "LIVRE" in ps
    assert "(80|8502)" in (ROOT / "parar.bat").read_text(encoding="utf-8")


def test_atalho_usa_o_icone_do_projeto():
    ps = (ROOT / "scripts" / "criar_atalho.ps1").read_text(encoding="utf-8")
    assert "universal-shopping.ico" in ps and "iniciar.bat" in ps and "IconLocation" in ps
    assert "criar_atalho.ps1" in (ROOT / "criar_atalho.bat").read_text(encoding="utf-8")


def test_streamlit_aceita_o_endereco_proprio():
    cfg = (ROOT / ".streamlit" / "config.toml").read_text(encoding="utf-8")
    assert "corsAllowedOrigins" in cfg and "http://universalshopping.localhost" in cfg and "enableXsrfProtection = true" in cfg


def test_api_aceita_o_endereco_proprio_no_host():
    from fastapi.testclient import TestClient
    from backend.main import create_app
    assert TestClient(create_app()).get("/health", headers={"Host": "universalshopping.localhost"}).status_code == 200
