import re
from datetime import date
from pathlib import Path

import pytest

from scripts import build_site as bs

GOOD = {"SITE_BASE_URL": "https://exemplo.pt", "OPERATOR_NAME": "Ana Silva, Lda.", "CONTACT_EMAIL": "ana@exemplo.pt",
        "HOSTING_PROVIDER": "Hetzner Online GmbH", "RETENTION_DAYS": "90", "AFFILIATE_NOTE": "", "LEGAL_REVIEWED": ""}
TODAY = date(2026, 11, 4)


@pytest.fixture(scope="module")
def dist(tmp_path_factory):
    out = tmp_path_factory.mktemp("site") / "dist"
    bs.build(GOOD, dist=out, today=TODAY)
    return out


# ---------- validação ----------
def test_recusa_gerar_sem_os_dados_obrigatorios(tmp_path):
    with pytest.raises(ValueError) as e:
        bs.build({**GOOD, "OPERATOR_NAME": "", "HOSTING_PROVIDER": ""}, dist=tmp_path / "d")
    assert "OPERATOR_NAME em falta" in str(e.value) and "HOSTING_PROVIDER em falta" in str(e.value)
    assert not (tmp_path / "d").exists()                                          # nem sequer cria a pasta


@pytest.mark.parametrize("base,email,msg", [("http://exemplo.pt", "a@b.pt", "https://"), ("https://x.pt", "sem-arroba", "email"),
                                            ("https://x.pt", "a b@c.pt", "email"), ("https://x.pt", 'a"@c.pt', "email")])
def test_valida_url_e_email(tmp_path, base, email, msg):
    with pytest.raises(ValueError, match=msg):
        bs.build({**GOOD, "SITE_BASE_URL": base, "CONTACT_EMAIL": email}, dist=tmp_path / "d")


def test_draft_gera_com_marcas_visiveis(tmp_path):
    bs.build({k: "" for k in GOOD}, draft=True, dist=tmp_path / "d", today=TODAY)
    t = (tmp_path / "d" / "privacidade.html").read_text(encoding="utf-8")
    assert "[PREENCHER: OPERATOR_NAME]" in t and "[PREENCHER: CONTACT_EMAIL]" in t and 'class="draft"' in t


# ---------- conteúdo gerado ----------
def test_todas_as_marcas_foram_resolvidas(dist):
    for f in dist.rglob("*.html"):
        assert "{{" not in f.read_text(encoding="utf-8"), f.name
    assert "Ana Silva, Lda." in (dist / "privacidade.html").read_text(encoding="utf-8")


def test_dados_aparecem_onde_devem(dist):
    p = (dist / "privacidade.html").read_text(encoding="utf-8")
    for piece in ("Hetzner Online GmbH", "mailto:ana@exemplo.pt", "90 dias", "04/11/2026", 'href="https://exemplo.pt/privacidade.html"'):
        assert piece in p, piece
    assert 'rel="canonical" href="https://exemplo.pt/termos.html"' in (dist / "termos.html").read_text(encoding="utf-8")
    assert "WebApplication" in (dist / "index.html").read_text(encoding="utf-8")


def test_aviso_de_rascunho_ate_haver_revisao_juridica(tmp_path):
    t = lambda vals: (bs.build(vals, dist=tmp_path / "x", today=TODAY), (tmp_path / "x" / "termos.html").read_text(encoding="utf-8"))[1]
    assert 'class="draft"' in t(GOOD)                                              # por defeito: aviso visível
    assert 'class="draft"' not in t({**GOOD, "LEGAL_REVIEWED": "true"})            # só some quando alguém o declara
    assert 'class="draft"' in t({**GOOD, "LEGAL_REVIEWED": "talvez"})              # valores estranhos não contam como revisto


def test_os_valores_sao_escapados_contra_injecao_de_html(tmp_path):
    evil = {**GOOD, "OPERATOR_NAME": '<script>alert(1)</script>', "HOSTING_PROVIDER": '"><img src=x onerror=alert(2)>',
            "AFFILIATE_NOTE": "<b>x</b>"}
    bs.build(evil, dist=tmp_path / "e", today=TODAY)
    for f in (tmp_path / "e").glob("*.html"):
        text = f.read_text(encoding="utf-8")
        assert "<script>alert" not in text and "<img src=x" not in text and "<b>x</b>" not in text, f.name
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in (tmp_path / "e" / "termos.html").read_text(encoding="utf-8")


def test_marca_desconhecida_no_modelo_falha_em_vez_de_passar():
    with pytest.raises(ValueError, match="desconhecida"):
        bs.render("olá {{NAO_EXISTE}}", GOOD, draft=False)


# ---------- privacidade e acessibilidade do próprio site ----------
def test_nenhum_recurso_externo_e_carregado(dist):
    external = re.compile(r"""(?:src|href)\s*=\s*["']https?://(?!(?:www\.)?exemplo\.pt)""", re.I)
    for f in list(dist.rglob("*.html")) + list(dist.rglob("*.css")):
        text = f.read_text(encoding="utf-8")
        for m in external.finditer(text):
            tag = text[max(0, m.start() - 12): m.start()]
            assert "<a " in tag or "<a\n" in tag, f"{f.name}: recurso externo {text[m.start(): m.start() + 70]!r}"   # só <a href> a sites oficiais
        assert "@import" not in text and "googleapis" not in text and "gstatic" not in text and "<script src" not in text.lower()


def test_so_ha_ligacoes_externas_a_entidades_oficiais(dist):
    hosts = set()
    for f in dist.rglob("*.html"):
        hosts |= set(re.findall(r'<a [^>]*href="https?://(?!(?:www\.)?exemplo\.pt)([^/"]+)', f.read_text(encoding="utf-8")))
    assert hosts <= {"www.cnpd.pt", "www.consumidor.gov.pt"}, hosts


def test_paginas_tem_idioma_titulo_descricao_e_salto(dist):
    for name in ("index.html", "privacidade.html", "termos.html", "cookies.html"):
        t = (dist / name).read_text(encoding="utf-8")
        assert '<html lang="pt-PT">' in t and "<title>" in t and 'name="description"' in t and 'class="skip"' in t, name
        assert t.count("<h1") == 1, name
    assert 'name="robots" content="noindex"' in (dist / "404.html").read_text(encoding="utf-8")


def test_rodape_tem_as_tres_paginas_legais_em_todas(dist):
    for name in ("index.html", "privacidade.html", "termos.html", "cookies.html"):
        t = (dist / name).read_text(encoding="utf-8")
        for link in ("/privacidade.html", "/termos.html", "/cookies.html"):
            assert f'href="{link}"' in t, (name, link)


def test_cookies_declara_so_os_necessarios(dist):
    t = (dist / "cookies.html").read_text(encoding="utf-8")
    assert "_streamlit_xsrf" in t and "estritamente necessários" in t and "Google Analytics" in t           # diz o que NÃO usa


def test_privacidade_cobre_os_pontos_do_rgpd(dist):
    t = (dist / "privacidade.html").read_text(encoding="utf-8")
    for piece in ("responsável", "art. 6.º", "Consentimento", "portabilidade", "CNPD", "Os meus dados", "transferências".capitalize(), "Menores", "Durante quanto tempo"):
        assert piece.lower() in t.lower(), piece


# ---------- ficheiros técnicos ----------
def test_robots_sitemap_e_security(dist):
    assert "Disallow: /app/" in (dist / "robots.txt").read_text() and "Sitemap: https://exemplo.pt/sitemap.xml" in (dist / "robots.txt").read_text()
    sm = (dist / "sitemap.xml").read_text()
    assert sm.count("<url>") == 4 and "https://exemplo.pt/privacidade.html" in sm and "2026-11-04" in sm and "/app" not in sm
    sec = (dist / ".well-known" / "security.txt").read_text()
    assert "Contact: mailto:ana@exemplo.pt" in sec and "Expires: 2027-11-04" in sec


def test_letras_e_estilos_copiados_e_sem_dependencias_externas(dist):
    assert (dist / "assets" / "fonts" / "bricolage-grotesque.woff2").stat().st_size > 10_000
    assert (dist / "assets" / "fonts" / "instrument-sans.woff2").stat().st_size > 10_000
    css = (dist / "assets" / "site.css").read_text(encoding="utf-8")
    assert 'url("fonts/bricolage-grotesque.woff2")' in css and "prefers-color-scheme: dark" in css and "prefers-reduced-motion" in css


def test_reconstruir_apaga_o_que_ficou_de_antes(tmp_path):
    out = tmp_path / "d"
    bs.build(GOOD, dist=out, today=TODAY)
    (out / "lixo-antigo.html").write_text("x")
    bs.build(GOOD, dist=out, today=TODAY)
    assert not (out / "lixo-antigo.html").exists()


def test_main_devolve_erro_sem_dados(monkeypatch, capsys):
    for k in ("SITE_BASE_URL", "OPERATOR_NAME", "CONTACT_EMAIL", "HOSTING_PROVIDER"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(bs.settings, "site_base_url", "")
    monkeypatch.setattr(bs.settings, "operator_name", "")
    monkeypatch.setattr(bs.settings, "contact_email", "")
    monkeypatch.setattr(bs.sys, "argv", ["build_site"])
    assert bs.main() == 1 and "em falta" in capsys.readouterr().err
