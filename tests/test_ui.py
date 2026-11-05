import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "frontend"))
import ui  # noqa: E402


def row(**kw):
    base = {"Score": 80.0, "Total (€)": 79.9, "Preço (€)": 74.91, "Portes (€)": 4.99, "Loja": "pc_diga", "Envio de": "PT",
            "Entrega (dias)": 3, "Garantia (meses)": 36, "Risco vendedor": "Baixo", "Vendedor": "PCDiga", "Estado": "Novo",
            "Seguro": "🔒", "Título": "SSD Kingston NV2 1TB", "Imagem": "https://img.pcdiga.com/a.jpg", "Link": "https://www.pcdiga.com/ssd"}
    base.update(kw)
    return base


# ---------- segurança ----------
@pytest.mark.parametrize("bad", ["javascript:alert(1)", "JaVaScRiPt:alert(1)", "data:text/html,<script>1</script>", "vbscript:x",
                                 "//evil.com/x", "/relativo", "", None, 5, "https://", "ftp://x.com/a", "https://[::1"])
def test_safe_href_recusa_o_que_nao_e_http(bad):
    assert ui.safe_href(bad) is None


def test_safe_href_aceita_http_e_https():
    assert ui.safe_href(" https://loja.pt/p?a=1&b=2 ") == "https://loja.pt/p?a=1&b=2"
    assert ui.safe_href("http://loja.pt/") == "http://loja.pt/"


def test_titulo_e_vendedor_com_html_sao_escapados():
    html = ui.card_html(row(**{"Título": '<script>alert(1)</script><img src=x onerror=alert(2)>', "Vendedor": '"><b>x</b>', "Loja": "<i>loja</i>"}))
    for raw in ("<script>", "<img src=x", "<b>x</b>", "<i>loja</i>"):
        assert raw not in html
    assert "&lt;script&gt;" in html


def test_link_perigoso_nao_vira_href_nem_imagem():
    html = ui.card_html(row(Link="javascript:alert(1)", Imagem="javascript:alert(2)"))
    assert "javascript:" not in html and 'class="uas-cta off"' in html and "<img" not in html


def test_link_externo_abre_de_forma_segura():
    html = ui.card_html(row())
    assert 'target="_blank"' in html and 'rel="noopener noreferrer nofollow sponsored"' in html and 'referrerpolicy="no-referrer"' in html


def test_aspas_no_url_nao_partem_o_atributo():
    html = ui.card_html(row(Link='https://loja.pt/p?x="onmouseover="alert(1)'))
    assert '"onmouseover=' not in html and "&quot;" in html


# ---------- formatação ----------
@pytest.mark.parametrize("v,exp", [(79.9, "79,90 €"), (1234.5, "1 234,50 €"), (0, "0,00 €"), (1000000, "1 000 000,00 €"), (-5.5, "-5,50 €"),
                                   (None, "—"), ("x", "—"), ("12.3", "12,30 €")])
def test_fmt_eur(v, exp):
    assert ui.fmt_eur(v) == exp


def test_nome_da_loja():
    assert ui.store_label("pc_diga") == "Pc Diga" and ui.store_label("") == ""


# ---------- conteúdo do cartão ----------
def test_cartao_completo():
    html = ui.card_html(row(), ["Mais barato"])
    for piece in ("79,90 €", "+ 4,99 € de portes", "Preço 74,91 €", "Entrega até 3 dias", "Garantia de 36 meses", "Link seguro",
                  "Vendido por PCDiga", "Mais barato", "Ver na loja", "Pc Diga"):
        assert piece in html, piece
    assert "Novo" not in html                       # "novo" é o normal: só se destacam os outros estados


def test_portes_gratis_desconhecidos_e_estados():
    assert "Portes grátis" in ui.card_html(row(**{"Portes (€)": 0.0}))
    assert "Preço 74,91" not in ui.card_html(row(**{"Portes (€)": 0.0}))
    assert "Portes por confirmar" in ui.card_html(row(**{"Portes (€)": None}))
    assert "Usado em segunda mão" in ui.card_html(row(Estado="Usado"))
    assert "Recondicionado" in ui.card_html(row(Estado="Recondicionado"))


def test_riscos_e_link_nao_seguro():
    assert "Vendedor de risco alto" in ui.card_html(row(**{"Risco vendedor": "Alto"}))
    assert "Vendedor de risco médio" in ui.card_html(row(**{"Risco vendedor": "Médio"}))
    assert "risco" not in ui.card_html(row(**{"Risco vendedor": "Baixo"}))
    h = ui.card_html(row(Seguro="⚠️"))
    assert "Verifica o link" in h and "Link seguro" not in h


def test_campos_em_falta_nao_rebentam():
    html = ui.card_html({"Título": "Só título", "Loja": "x", "Link": "https://x.com/a"})
    assert "Só título" in html and "—" in html and "Portes por confirmar" in html
    assert ui.card_html({}) .startswith("<article")


# ---------- selos ----------
def test_selos_mais_barato_e_melhor_valor():
    rows = [row(Link="https://a.pt/1", **{"Total (€)": 50.0, "Score": 60.0}), row(Link="https://b.pt/2", **{"Total (€)": 90.0, "Score": 95.0}),
            row(Link="https://c.pt/3", **{"Total (€)": 70.0, "Score": 70.0})]
    b = ui.pick_badges(rows)
    assert b == {"https://a.pt/1": ["Mais barato"], "https://b.pt/2": ["Melhor valor"]}


def test_selos_no_mesmo_artigo_e_com_um_so():
    rows = [row(Link="https://a.pt/1", **{"Total (€)": 50.0, "Score": 90.0}), row(Link="https://b.pt/2", **{"Total (€)": 90.0, "Score": 10.0})]
    assert ui.pick_badges(rows)["https://a.pt/1"] == ["Mais barato", "Melhor valor"]
    assert ui.pick_badges(rows[:1]) == {} and ui.pick_badges([]) == {}


# ---------- blocos ----------
def test_blocos_html():
    assert "82 lojas de 9 países" in ui.hero_html(82, 9)
    s = ui.summary_html(42, 9, 79.9)
    assert "<b>42</b> artigos" in s and "79,90 €" in s and "desde" not in ui.summary_html(0, 0, None)
    assert "82 lojas ligadas" in ui.top_html(82)


def test_css_responsivo_e_acessivel():
    css = ui.CSS
    assert "auto-fill" in css and "minmax(min(100%" in css                        # grelha que se ajusta
    assert "prefers-color-scheme: dark" in css and "prefers-reduced-motion" in css and ":focus-visible" in css
    assert "@media (max-width: 640px)" in css
    assert "font-display: swap" in css                                              # sem bloquear o texto enquanto a fonte carrega


# ---------- honestidade: estimativas e produtos digitais ----------
def test_estimativas_dizem_que_o_sao():
    h = ui.card_html(row(**{"Entrega estimada": True, "Garantia estimada": True}))
    assert "Entrega típica até 3 dias" in h and "Garantia legal de 36 meses" in h
    h2 = ui.card_html(row())
    assert "Entrega até 3 dias" in h2 and "Garantia de 36 meses" in h2 and "típica" not in h2


def test_produto_digital_sem_entrega_garantia_nem_portes():
    h = ui.card_html(row(**{"Digital": True, "Portes (€)": 0.0, "Entrega (dias)": 0, "Garantia (meses)": None}))
    assert "Entrega digital imediata" in h and "Sem portes" in h and "Garantia" not in h and "Portes por confirmar" not in h


def test_titulo_do_cartao_nao_usa_h3_para_nao_herdar_o_estilo_do_streamlit():
    h = ui.card_html(row())
    assert 'class="uas-title" role="heading" aria-level="3"' in h and "<h3" not in h


# ---------- gráfico, favoritos, estado, contexto de preço ----------
def test_sparkline():
    svg = ui.sparkline_svg([50, 40, 45, 38])
    assert svg.startswith("<svg") and 'role="img"' in svg and "polyline" in svg and "38,00 €" in svg      # etiqueta acessível
    assert ui.sparkline_svg([50]) == "" and ui.sparkline_svg([]) == "" and ui.sparkline_svg([0, -1, None]) == ""
    flat = ui.sparkline_svg([10, 10, 10])
    assert "nan" not in flat.lower() and "polyline" in flat                                     # preço constante não divide por zero


def test_tendencia():
    assert ui.trend_text([100, 80]) == "20% mais barato desde o 1.º registo"
    assert ui.trend_text([80, 100]) == "25% mais caro desde o 1.º registo"
    assert ui.trend_text([100, 100.4]) == "Preço estável desde o 1.º registo"
    assert ui.trend_text([100]) is None and ui.trend_text(None) is None


def fav(**kw):
    base = {"title": "SSD Kingston 1TB", "store": "pcdiga", "url": "https://www.pcdiga.com/ssd", "image_url": "https://i.pcdiga.com/a.jpg",
            "last_price": 79.9, "target_price": 70.0, "below_target": False, "note": "para o PC novo", "folder": "Build PC"}
    base.update(kw)
    return base


def test_cartao_de_favorito():
    h = ui.fav_card_html(fav(), [100, 90, 79.9])
    for piece in ("79,90 €", "Faltam 9,90 € para o alvo (70,00 €)", "20% mais barato", "Build PC", "para o PC novo", "uas-spark", "Ver na loja"):
        assert piece in h, piece
    assert "No teu preço-alvo" in ui.fav_card_html(fav(below_target=True, last_price=65.0))
    assert "Sem preço-alvo" in ui.fav_card_html(fav(target_price=None))
    assert "Sem preço registado" in ui.fav_card_html(fav(last_price=None, target_price=None))
    assert "uas-spark" not in ui.fav_card_html(fav(), [50])


def test_cartao_de_favorito_e_seguro():
    h = ui.fav_card_html(fav(title="<script>x</script>", note='"><b>x</b>', url="javascript:alert(1)", image_url="javascript:1", folder="<i>x</i>"))
    assert "<script>" not in h and "<b>x</b>" not in h and "<i>x</i>" not in h and "javascript:" not in h and "Link indisponível" in h


def test_resumo_dos_favoritos_e_estado():
    s = ui.fav_summary_html(3, 250.5, 1)
    assert "<b>3</b> artigos" in s and "250,50 €" in s and "<b>1</b> no preço-alvo" in s
    assert "<b>1</b> artigo<" in ui.fav_summary_html(1, 10, 0) and "preço-alvo" not in ui.fav_summary_html(1, 10, 0)
    on, off = ui.status_line_html("IA", True, "Ligado."), ui.status_line_html("IA", False, "<b>x</b>")
    assert '<i class="ok">' in on and '<i class="off">' in off and "&lt;b&gt;" in off and 'class="mid"' in ui.status_line_html("x", None)


def test_selos_de_historico_e_relevancia_no_cartao():
    h = ui.card_html(row(**{"Histórico": "Mais baixo que registámos", "Histórico tom": "good", "Pouco relevante": True}))
    assert "Mais baixo que registámos" in h and "Pode não ser o que pediste" in h
    assert "uas-pill rose" in ui.card_html(row(**{"Histórico": "12% acima da média", "Histórico tom": "rose"}))
    assert "Pode não ser" not in ui.card_html(row()) and "registámos" not in ui.card_html(row())


# ---------- RGPD: letras servidas localmente ----------
def test_nenhum_pedido_a_terceiros_nas_letras():
    css = ui.build_css("/app/app/static/fonts/")
    assert "googleapis" not in css and "gstatic" not in css and "@import" not in css
    assert 'url("/app/app/static/fonts/bricolage-grotesque.woff2")' in css and 'url("/app/app/static/fonts/instrument-sans.woff2")' in css
    assert "__FONT_BASE__" not in css and ui.CSS == ui.build_css()
    from pathlib import Path
    fonts = Path(__file__).resolve().parent.parent / "frontend" / "static" / "fonts"
    assert (fonts / "bricolage-grotesque.woff2").stat().st_size > 10_000 and (fonts / "instrument-sans.woff2").stat().st_size > 10_000
    assert (fonts / "LICENSE.txt").exists()


def test_rodape_legal():
    f = ui.footer_html("https://exemplo.pt/", "Ana Silva", "ana@exemplo.pt")
    for piece in ("https://exemplo.pt/privacidade.html", "/termos.html", "/cookies.html", "mailto:ana@exemplo.pt", "Ana Silva"):
        assert piece in f, piece
    assert 'rel="noopener noreferrer"' in f
    assert ui.footer_html("", "x", "y@z.pt") == "" and ui.footer_html("javascript:alert(1)") == ""                    # sem URL válido: nada
    assert "mailto" not in ui.footer_html("https://x.pt", contact='a@b.pt"><script>')
    assert "&lt;script&gt;" in ui.footer_html("https://x.pt", operator="<script>x</script>")


def test_ecra_de_entrada_escapa_a_mensagem():
    assert "&lt;b&gt;" in ui.login_html("<b>x</b>") and "<b>x</b>" not in ui.login_html("<b>x</b>")
