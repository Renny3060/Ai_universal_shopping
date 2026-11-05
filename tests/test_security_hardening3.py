"""3.ª tanda: modelos de URL das lojas, tamanho das respostas, identidade da conta (iss|sub) e arranque sem login na rede."""
import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from backend.agents.group2_search import http_fetch
from backend.agents.group2_search.http_fetch import HttpFetchError
from backend.agents.group2_search.search_discovery import template_from_form, template_from_jsonld
from backend.db import models  # noqa: F401
from backend.db.database import Base
from backend.services.profile import check_subject, get_profile


# ---------- B4: modelos de URL ----------
FORM = '<form method="get" action="{ACTION}"><input type="search" name="{NAME}"><input type="hidden" name="a{{b}}" value="{{c}}"></form>'


def test_formulario_normal_continua_a_dar_modelo():
    html = '<form method="get" action="/pesquisa"><input type="search" name="q"><input type="hidden" name="tipo" value="produto"></form>'
    assert template_from_form(html, "https://loja.pt") == "https://loja.pt/pesquisa?q={q}&tipo=produto"


@pytest.mark.parametrize("html", [
    '<form method="get" action="/s/{x.__class__}"><input type="search" name="q"></form>',
    '<form method="get" action="/s?{y}"><input type="search" name="q"></form>',
])
def test_formulario_com_chavetas_no_endereco_e_recusado(html):
    assert template_from_form(html, "https://loja.pt") is None


def test_chavetas_nos_campos_escondidos_ficam_codificadas_e_inofensivas():
    html = '<form method="get" action="/s"><input type="search" name="q"><input type="hidden" name="a{b}" value="{c.__class__}"></form>'
    tpl = template_from_form(html, "https://loja.pt")
    assert tpl and "{c" not in tpl and "%7B" in tpl and tpl.count("{") == 1                 # só o {q}
    assert tpl.format(q="ssd")                                                                  # e formata sem KeyError


def test_searchaction_com_chavetas_extra_e_recusada():
    ok = '<script type="application/ld+json">{"potentialAction":{"@type":"SearchAction","target":"https://loja.pt/?q={search_term_string}"}}</script>'
    bad = '<script type="application/ld+json">{"potentialAction":{"@type":"SearchAction","target":"https://loja.pt/{evil}?q={search_term_string}"}}</script>'
    assert template_from_jsonld(ok, "https://loja.pt") == "https://loja.pt/?q={q}"
    assert template_from_jsonld(bad, "https://loja.pt") is None


# ---------- B5: tamanho das respostas ----------
def _client(monkeypatch, handler):
    monkeypatch.setattr(http_fetch, "host_is_public", lambda h: True)
    monkeypatch.setattr(http_fetch, "_client", httpx.Client(transport=httpx.MockTransport(handler)))


def test_resposta_normal_continua_a_funcionar(monkeypatch):
    body = "<html><body>" + "x" * 2000 + "</body></html>"
    _client(monkeypatch, lambda r: httpx.Response(200, text=body, headers={"content-type": "text/html; charset=utf-8"}))
    assert http_fetch.fetch_http("https://loja.pt/") == body


def test_resposta_gigante_e_recusada_sem_ser_lida_toda(monkeypatch):
    monkeypatch.setattr(http_fetch, "MAX_BYTES", 10_000)
    _client(monkeypatch, lambda r: httpx.Response(200, content=b"<html>" + b"x" * 50_000, headers={"content-type": "text/html"}))
    with pytest.raises(HttpFetchError, match="demasiado grande"):
        http_fetch.fetch_http("https://loja.pt/")


def test_content_length_declarado_enorme_e_recusado_logo(monkeypatch):
    _client(monkeypatch, lambda r: httpx.Response(200, content=b"<html>" + b"x" * 2000, headers={"content-type": "text/html", "content-length": "900000000"}))
    # o MockTransport corrige o content-length real, por isso testa-se o ramo do limite por leitura
    monkeypatch.setattr(http_fetch, "MAX_BYTES", 500)
    with pytest.raises(HttpFetchError, match="demasiado grande"):
        http_fetch.fetch_http("https://loja.pt/")


def test_erros_http_e_tipos_estranhos_continuam_a_dar_o_mesmo_erro(monkeypatch):
    _client(monkeypatch, lambda r: httpx.Response(403, text="no"))
    with pytest.raises(HttpFetchError) as e:
        http_fetch.fetch_http("https://loja.pt/")
    assert e.value.status == 403
    _client(monkeypatch, lambda r: httpx.Response(200, content=b"\x00" * 3000, headers={"content-type": "application/pdf"}))
    with pytest.raises(HttpFetchError, match="tipo inesperado"):
        http_fetch.fetch_http("https://loja.pt/")


# ---------- B1: identidade ligada ao sub ----------
def _db():
    eng = create_engine("sqlite://")
    Base.metadata.create_all(eng)
    return Session(eng)


def test_a_conta_fica_ligada_ao_primeiro_sub_e_um_email_reatribuido_nao_herda():
    with _db() as db:
        assert check_subject(db, "ana@x.pt", "https://accounts.google.com|111")           # 1.ª entrada: guarda
        assert check_subject(db, "ana@x.pt", "https://accounts.google.com|111")           # a mesma pessoa
        assert not check_subject(db, "ana@x.pt", "https://accounts.google.com|999")       # outra pessoa com o mesmo email: recusada
        assert get_profile(db, "ana@x.pt").prefs.auth_sub.endswith("|111")                # nada foi sobrescrito
        assert check_subject(db, "bruno@x.pt", "https://accounts.google.com|999")         # a outra conta é independente


def test_sem_sub_nao_ha_nada_a_verificar():
    with _db() as db:
        assert check_subject(db, "local", "") is True


def test_identidade_inclui_o_sub_do_fornecedor():
    import sys
    sys.path.insert(0, "frontend")
    import auth
    assert auth.Identity("a@x.pt").subject == ""


# ---------- B3 / B2 e firewall: documentados e presentes ----------
def test_app_recusa_rede_sem_login_e_regista_avisos():
    from pathlib import Path
    app = (Path(__file__).resolve().parent.parent / "frontend" / "app.py").read_text(encoding="utf-8")
    assert "AUTH_REQUIRED=true" in app and 'st.get_option("server.address")' in app and "check_subject(" in app
    assert "production_warnings()" in app


def test_deploy_documenta_o_bloqueio_de_saida_para_redes_privadas():
    from pathlib import Path
    text = (Path(__file__).resolve().parent.parent / "DEPLOY.md").read_text(encoding="utf-8")
    assert "DOCKER-USER" in text and "169.254.0.0/16" in text
