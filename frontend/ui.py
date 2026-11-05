"""Apresentação da interface: tema, cartões de produto e blocos HTML.

Funções puras (sem Streamlit) para se poderem testar. Tudo o que vem das lojas (títulos, nomes, URLs)
passa por `esc`/`safe_href` antes de entrar em HTML: um título com <script> ou um link `javascript:` não pode
chegar ao browser.

Identidade: azul-tinta e verde de poupança sobre cinzento frio; o PREÇO é a figura principal (algarismos grandes
e tabulares). Bricolage Grotesque nos títulos e preços, Instrument Sans no texto."""
import html
from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit

# As letras são servidas pelo próprio servidor (frontend/static/fonts, licença OFL). Carregá-las do Google Fonts enviaria o IP de
# cada visitante ao Google sem consentimento, o que na UE é um problema de RGPD (há decisões judiciais sobre isto).
FONT_FACES = """
@font-face { font-family: "Bricolage Grotesque"; font-style: normal; font-weight: 500 800; font-display: swap;
  src: url("__FONT_BASE__/bricolage-grotesque.woff2") format("woff2"); }
@font-face { font-family: "Instrument Sans"; font-style: normal; font-weight: 400 600; font-display: swap;
  src: url("__FONT_BASE__/instrument-sans.woff2") format("woff2"); }
"""
DEFAULT_FONT_BASE = "/app/static/fonts"            # onde o Streamlit serve frontend/static (sem server.baseUrlPath)

CONDITION_LABEL = {"Novo": "Novo", "Recondicionado": "Recondicionado", "Usado": "Usado em segunda mão"}


def esc(value) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def safe_href(url: Optional[str]) -> Optional[str]:
    """Só devolve o endereço se for http(s) com domínio; `javascript:`, `data:` e semelhantes dão None."""
    if not url or not isinstance(url, str):
        return None
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return None
    return url.strip()


def fmt_eur(value) -> str:
    """1234.5 -> '1 234,50 €' (espaço fino entre milhares, vírgula decimal)."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return "—"
    whole, dec = f"{abs(v):,.2f}".split(".")
    return f"{'-' if v < 0 else ''}{whole.replace(',', ' ')},{dec} €"


def store_label(store: str) -> str:
    return (store or "").replace("_", " ").strip().title()


def pick_badges(rows: list[dict]) -> dict[str, list[str]]:
    """Selos de destaque por URL: 'Mais barato' (menor total) e 'Melhor valor' (maior score). Só com 2+ artigos."""
    out: dict[str, list[str]] = {}
    if len(rows) < 2:
        return out
    cheapest = min(rows, key=lambda r: r.get("Total (€)") if r.get("Total (€)") is not None else float("inf"))
    best = max(rows, key=lambda r: r.get("Score") or 0)
    out.setdefault(cheapest["Link"], []).append("Mais barato")
    if (best.get("Score") or 0) > 0:
        out.setdefault(best["Link"], []).append("Melhor valor")
    return out


def _pill(text: str, tone: str = "") -> str:
    return f'<span class="uas-pill {tone}">{esc(text)}</span>'


def card_html(row: dict, flags: Optional[list[str]] = None) -> str:
    """Cartão de produto. `row` é uma linha de ui_formatter.to_rows."""
    title = esc(row.get("Título"))
    store = esc(store_label(row.get("Loja", "")))
    href = safe_href(row.get("Link"))
    image = safe_href(row.get("Imagem"))
    total = row.get("Total (€)")
    price = row.get("Preço (€)")
    shipping = row.get("Portes (€)")

    media = (f'<img src="{esc(image)}" alt="" loading="lazy" decoding="async" referrerpolicy="no-referrer">' if image else "")
    flag_html = "".join(f'<span class="uas-flag {"best" if f == "Mais barato" else "value"}">{esc(f)}</span>' for f in (flags or []))

    if row.get("Digital"):
        ship = '<span class="uas-ship good">Sem portes</span>'
    elif shipping is None:
        ship = '<span class="uas-ship warn">Portes por confirmar</span>'
    elif shipping == 0:
        ship = '<span class="uas-ship good">Portes grátis</span>'
    else:
        ship = f'<span class="uas-ship">+ {esc(fmt_eur(shipping))} de portes</span>'

    pills = []
    cond = row.get("Estado")
    if cond and cond != "Novo":
        pills.append(_pill(CONDITION_LABEL.get(cond, cond), "amber"))
    if row.get("Digital"):
        pills.append(_pill("Entrega digital imediata", "good"))
    elif row.get("Entrega (dias)"):
        label = "Entrega típica até" if row.get("Entrega estimada") else "Entrega até"
        pills.append(_pill(f"{label} {int(row['Entrega (dias)'])} dias"))
    if row.get("Garantia (meses)") and not row.get("Digital"):
        label = "Garantia legal" if row.get("Garantia estimada") else "Garantia"
        pills.append(_pill(f"{label} de {int(row['Garantia (meses)'])} meses"))
    risk = row.get("Risco vendedor")
    if risk == "Alto":
        pills.append(_pill("Vendedor de risco alto", "rose"))
    elif risk == "Médio":
        pills.append(_pill("Vendedor de risco médio", "amber"))
    if row.get("Histórico"):
        pills.insert(0, _pill(row["Histórico"], "good" if row.get("Histórico tom") == "good" else "rose"))
    if row.get("Pouco relevante"):
        pills.insert(0, _pill("Pode não ser o que pediste", "amber"))
    pills.append(_pill("Link seguro", "good") if row.get("Seguro") == "🔒" else _pill("Verifica o link antes de comprar", "rose"))
    seller = row.get("Vendedor")
    seller_html = f'<div class="uas-seller">Vendido por {esc(seller)}</div>' if seller else ""

    cta = (f'<a class="uas-cta" href="{esc(href)}" target="_blank" rel="noopener noreferrer nofollow sponsored">Ver na loja</a>'
           if href else '<span class="uas-cta off">Link indisponível</span>')
    breakdown = f'<div class="uas-break">Preço {esc(fmt_eur(price))}</div>' if price is not None and total is not None and shipping != 0 else ""
    return (
        '<article class="uas-card">'
        f'<div class="uas-media"><span class="uas-ph">{esc(store[:1])}</span>{media}<div class="uas-flags">{flag_html}</div></div>'
        '<div class="uas-body">'
        f'<div class="uas-store">{store}</div>'
        f'<div class="uas-title" role="heading" aria-level="3" title="{title}">{title}</div>'
        f'<div class="uas-price"><span class="uas-total">{esc(fmt_eur(total))}</span>{ship}</div>'
        f"{breakdown}"
        f'<div class="uas-pills">{"".join(pills)}</div>'
        f"{seller_html}"
        f"{cta}"
        "</div></article>"
    )


def sparkline_svg(values: list, width: int = 160, height: int = 36) -> str:
    """Gráfico de linha minúsculo da evolução do preço. Com menos de 2 pontos não desenha nada."""
    pts = [float(v) for v in (values or []) if isinstance(v, (int, float)) and v > 0]
    if len(pts) < 2:
        return ""
    lo, hi = min(pts), max(pts)
    span = (hi - lo) or 1.0
    pad = 4
    step = (width - 2 * pad) / (len(pts) - 1)
    coords = [(pad + i * step, pad + (hi - v) / span * (height - 2 * pad)) for i, v in enumerate(pts)]
    path = " ".join(f"{x:.1f},{y:.1f}" for x, y in coords)
    x, y = coords[-1]
    label = f"Evolução do preço: de {fmt_eur(pts[0])} para {fmt_eur(pts[-1])}, mínimo {fmt_eur(lo)}, máximo {fmt_eur(hi)}"
    return (f'<svg class="uas-spark" viewBox="0 0 {width} {height}" width="{width}" height="{height}" role="img" aria-label="{esc(label)}">'
            f'<polyline points="{path}" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>'
            f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3" fill="currentColor"/></svg>')


def trend_text(values: list) -> Optional[str]:
    """'12% mais barato desde o 1.º registo' / '5% mais caro...'; None se não há pelo menos 2 registos ou a variação é < 1%."""
    pts = [float(v) for v in (values or []) if isinstance(v, (int, float)) and v > 0]
    if len(pts) < 2 or pts[0] <= 0:
        return None
    pct = (pts[-1] - pts[0]) / pts[0] * 100
    if abs(pct) < 1:
        return "Preço estável desde o 1.º registo"
    return f"{abs(pct):.0f}% mais {'barato' if pct < 0 else 'caro'} desde o 1.º registo"


def fav_card_html(fav: dict, history: Optional[list] = None) -> str:
    """Cartão de favorito. fav: {title, store, url, image_url, last_price, target_price, below_target, note, folder}."""
    title, store = esc(fav.get("title")), esc(store_label(fav.get("store", "")))
    href, image = safe_href(fav.get("url")), safe_href(fav.get("image_url"))
    last, target = fav.get("last_price"), fav.get("target_price")
    media = f'<img src="{esc(image)}" alt="" loading="lazy" decoding="async" referrerpolicy="no-referrer">' if image else ""
    pills = []
    if fav.get("below_target"):
        pills.append(_pill("No teu preço-alvo", "good"))
    elif target and last:
        pills.append(_pill(f"Faltam {fmt_eur(last - target)} para o alvo ({fmt_eur(target)})"))
    elif not target:
        pills.append(_pill("Sem preço-alvo"))
    trend = trend_text(history or [])
    if trend:
        pills.append(_pill(trend, "good" if "barato" in trend else ("rose" if "caro" in trend else "")))
    note = f'<div class="uas-seller">{esc(fav.get("note"))}</div>' if fav.get("note") else ""
    cta = (f'<a class="uas-cta" href="{esc(href)}" target="_blank" rel="noopener noreferrer nofollow sponsored">Ver na loja</a>'
           if href else '<span class="uas-cta off">Link indisponível</span>')
    price = f'<span class="uas-total">{esc(fmt_eur(last))}</span>' if last else '<span class="uas-ship warn">Sem preço registado</span>'
    spark = f'<div class="uas-sparkwrap">{sparkline_svg(history or [])}</div>' if len(history or []) >= 2 else ""
    return (
        '<article class="uas-card">'
        f'<div class="uas-media"><span class="uas-ph">{esc(store[:1])}</span>{media}'
        f'<div class="uas-flags"><span class="uas-flag">{esc(fav.get("folder"))}</span></div></div>'
        '<div class="uas-body">'
        f'<div class="uas-store">{store}</div>'
        f'<div class="uas-title" role="heading" aria-level="3" title="{title}">{title}</div>'
        f'<div class="uas-price">{price}</div>{spark}'
        f'<div class="uas-pills">{"".join(pills)}</div>{note}{cta}'
        "</div></article>"
    )


def fav_summary_html(n: int, total: float, n_target: int) -> str:
    target = f'<span><b>{int(n_target)}</b> no preço-alvo</span>' if n_target else ""
    return (f'<div class="uas-summary"><span><b>{int(n)}</b> {"artigo" if n == 1 else "artigos"}</span>'
            f'<span>total <b>{esc(fmt_eur(total))}</b></span>{target}</div>')


def status_line_html(label: str, ok: Optional[bool], detail: str = "") -> str:
    tone = {True: "ok", False: "off", None: "mid"}[ok]
    extra = f'<span class="uas-status-d">{esc(detail)}</span>' if detail else ""
    return f'<div class="uas-status"><i class="{tone}"></i><span><b>{esc(label)}</b>{extra}</span></div>'


def hero_html(n_stores: int, n_countries: int) -> str:
    return (
        '<div class="uas-hero-copy">'
        '<h1>Compra ao preço certo, com portes e garantia já contados.</h1>'
        f'<p>Pesquisamos {int(n_stores)} lojas de {int(n_countries)} países ao mesmo tempo e mostramos o total real: '
        'preço, portes, impostos e prazo de entrega.</p></div>'
    )


def summary_html(n_items: int, n_stores: int, cheapest: Optional[float]) -> str:
    from_price = f' <span>desde <b>{esc(fmt_eur(cheapest))}</b></span>' if cheapest is not None else ""
    return (f'<div class="uas-summary"><span><b>{int(n_items)}</b> artigos</span>'
            f'<span>em <b>{int(n_stores)}</b> lojas</span>{from_price}</div>')


_CSS_BODY = """

:root {
  --ink: #0E1A3A; --ink-2: #51607F; --bg: #F3F5FA; --surface: #FFFFFF; --line: #DDE3EF;
  --brand: #2B50FF; --brand-ink: #FFFFFF; --good: #0B8F63; --good-bg: #E3F6EE;
  --amber: #8A5A00; --amber-bg: #FFF1D6; --rose: #B4234F; --rose-bg: #FDE6EE; --radius: 14px;
  --display: "Bricolage Grotesque", "Segoe UI", system-ui, sans-serif;
  --text: "Instrument Sans", "Segoe UI", system-ui, sans-serif;
}
@media (prefers-color-scheme: dark) {
  :root {
    --ink: #E8EDF9; --ink-2: #9FAECB; --bg: #0A1224; --surface: #121D36; --line: #25314F;
    --brand: #6F8CFF; --brand-ink: #0A1224; --good: #3DD6A0; --good-bg: #0F3A2D;
    --amber: #FFC766; --amber-bg: #3D2E0C; --rose: #FF8FB1; --rose-bg: #44162A;
  }
}

[data-testid="stApp"] { font-family: var(--text); }
[data-testid="stMain"] .block-container { max-width: 1280px; padding: 3.6rem clamp(12px, 3vw, 32px) 4rem; }   /* 3.6rem: abaixo da barra fixa do Streamlit */
[data-testid="stMain"] h1, [data-testid="stMain"] h2, [data-testid="stMain"] h3 { font-family: var(--display); letter-spacing: -0.01em; }

/* Barra de topo */
.uas-top { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 6px 2px 14px; }
.uas-brand { display: inline-flex; align-items: center; gap: .55rem; font-family: var(--display); font-weight: 800; font-size: 1.25rem; color: var(--ink); letter-spacing: -0.02em; }
.uas-brand i { font-style: normal; color: var(--brand); }
.uas-top small { color: var(--ink-2); font-size: 0.85rem; }

/* Cabeçalho de pesquisa */
[class*="st-key-hero"] {
  background: var(--ink); border-radius: 22px; padding: clamp(18px, 3.5vw, 40px);
  border: 0; gap: 0.9rem;
}
@media (prefers-color-scheme: dark) { [class*="st-key-hero"] { background: #16254A; } }
.uas-hero-copy h1 { color: #FFFFFF !important; font-size: clamp(1.55rem, 4.2vw, 2.7rem); line-height: 1.08; margin: 0 0 0.5rem; max-width: 22ch; font-weight: 800; }
.uas-hero-copy p { color: #C5D0EC; max-width: 62ch; margin: 0 0 0.6rem; font-size: clamp(0.95rem, 1.6vw, 1.05rem); line-height: 1.5; }
[class*="st-key-hero"] textarea { font-size: 1.05rem; border-radius: 12px; min-height: 84px; background: #FFFFFF; color: #0E1A3A; }
[class*="st-key-hero"] textarea::placeholder { color: #6B7794; }
[class*="st-key-hero"] label, [class*="st-key-hero"] [data-testid="stWidgetLabel"] { color: #C5D0EC; }
[class*="st-key-hero"] button[data-testid="stBaseButton-primary"],
[class*="st-key-hero"] button[data-testid="stBaseButton-primaryFormSubmit"] { background: var(--brand); color: #FFFFFF; border: 0; font-weight: 600; min-height: 46px; border-radius: 12px; width: 100%; }
[class*="st-key-chips"] button { border-radius: 999px; font-size: 0.85rem; padding: 2px 14px; min-height: 34px; background: rgba(255,255,255,0.10); color: #E8EDF9; border: 1px solid rgba(255,255,255,0.22); }
[class*="st-key-chips"] button:hover { background: rgba(255,255,255,0.20); border-color: rgba(255,255,255,0.5); }

/* Botões e separadores */
button[data-testid="stBaseButton-primary"] { background: var(--brand); color: var(--brand-ink); border: 0; font-weight: 600; border-radius: 10px; }
button[data-testid="stBaseButton-secondary"] { border-radius: 10px; border-color: var(--line); }
[data-baseweb="tab-list"] { gap: 6px; border-bottom: 1px solid var(--line); }
[data-baseweb="tab"] { font-family: var(--display); font-weight: 700; padding-inline: 14px; }

/* Grelha responsiva: as colunas do Streamlit passam a grelha que se ajusta à largura do ecrã */
[data-testid="stMain"] [data-testid="stHorizontalBlock"] {
  display: grid !important; grid-template-columns: repeat(auto-fill, minmax(min(100%, 270px), 1fr)); gap: 1rem; align-items: stretch;
}
[data-testid="stMain"] [data-testid="stColumn"] { width: auto !important; min-width: 0 !important; flex: none !important; }

/* Resumo e barra de ferramentas */
.uas-summary { display: flex; flex-wrap: wrap; gap: 6px 18px; align-items: baseline; color: var(--ink-2); font-size: 0.95rem; padding: 6px 2px; }
.uas-summary b { color: var(--ink); font-family: var(--display); font-size: 1.15rem; }

/* Cartão de produto */
[class*="st-key-card-"] { border: 1px solid var(--line); background: var(--surface); border-radius: var(--radius); padding: 0; gap: 0; overflow: hidden; transition: border-color .15s, box-shadow .15s; }
[class*="st-key-card-"]:hover { border-color: var(--brand); box-shadow: 0 6px 22px rgba(14, 26, 58, 0.10); }
[class*="st-key-card-"] [data-testid="stCheckbox"] { padding: 6px 14px 14px; }
[class*="st-key-card-"] [data-testid="stElementContainer"]:has([data-testid="stCheckbox"]) { width: 100%; border-top: 1px solid var(--line); }
[class*="st-key-card-"] [data-testid="stMarkdownContainer"] p { margin: 0; }
[class*="st-key-card-"] [data-testid="stMarkdown"], [class*="st-key-card-"] [data-testid="stMarkdownContainer"] { margin-bottom: 0 !important; }
[class*="st-key-card-"] [data-testid="stVerticalBlock"] { gap: 0; }
.uas-card { display: flex; flex-direction: column; }
.uas-media { position: relative; aspect-ratio: 4 / 3; background: #FFFFFF; display: grid; place-items: center; border-bottom: 1px solid var(--line); }
.uas-media img { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: contain; padding: 10px; background: #FFFFFF; }
.uas-ph { font-family: var(--display); font-weight: 800; font-size: 3rem; color: #C3CCE0; }
.uas-flags { position: absolute; top: 8px; left: 8px; display: flex; flex-wrap: wrap; gap: 6px; z-index: 2; }
.uas-flag { font-size: 0.78rem; font-weight: 600; padding: 3px 9px; border-radius: 999px; background: var(--ink); color: #FFFFFF; }
.uas-flag.best { background: var(--good); }
.uas-flag.value { background: var(--brand); }
.uas-body { display: flex; flex-direction: column; gap: 6px; padding: 12px 14px 14px; }
.uas-store { font-size: 0.82rem; color: var(--ink-2); font-weight: 500; }
.uas-title { font-family: var(--text) !important; font-size: 0.97rem !important; font-weight: 600; line-height: 1.3 !important; margin: 0 !important; padding: 0 !important; color: var(--ink);
  display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; min-height: 2.6em; max-height: 2.6em; }
.uas-price { display: flex; align-items: baseline; flex-wrap: wrap; gap: 4px 10px; }
.uas-total { font-family: var(--display); font-weight: 800; font-size: 1.65rem; letter-spacing: -0.02em; color: var(--ink); font-variant-numeric: tabular-nums; }
.uas-ship { font-size: 0.82rem; color: var(--ink-2); }
.uas-ship.good { color: var(--good); font-weight: 600; }
.uas-ship.warn { color: var(--amber); font-weight: 500; }
.uas-break { font-size: 0.8rem; color: var(--ink-2); margin-top: -4px; font-variant-numeric: tabular-nums; }
.uas-pills { display: flex; flex-wrap: wrap; gap: 5px; margin-top: 2px; }
.uas-pill { font-size: 0.75rem; padding: 2px 8px; border-radius: 999px; background: var(--bg); color: var(--ink-2); border: 1px solid var(--line); }
.uas-pill.good { background: var(--good-bg); color: var(--good); border-color: transparent; }
.uas-pill.amber { background: var(--amber-bg); color: var(--amber); border-color: transparent; }
.uas-pill.rose { background: var(--rose-bg); color: var(--rose); border-color: transparent; }
.uas-seller { font-size: 0.78rem; color: var(--ink-2); }
.uas-cta { display: block; text-align: center; margin-top: 6px; padding: 10px 12px; border-radius: 10px; background: var(--brand); color: var(--brand-ink) !important; font-weight: 600; text-decoration: none !important; }
.uas-cta:hover { filter: brightness(1.08); }
.uas-cta.off { background: var(--line); color: var(--ink-2) !important; }

/* Exemplos de pesquisa: linha de etiquetas, não grelha */
[class*="st-key-chips"] [data-testid="stHorizontalBlock"] { display: flex !important; flex-wrap: wrap; gap: 8px; }
[class*="st-key-chips"] [data-testid="stColumn"] { flex: 0 0 auto !important; width: auto !important; }

/* Pontos fortes (antes da primeira pesquisa) */
.uas-values { display: grid; grid-template-columns: repeat(auto-fit, minmax(240px, 1fr)); gap: 16px; margin: 22px 0 8px; }
.uas-value { padding: 4px 2px; }
.uas-value h3 { font-size: 1.05rem !important; margin: 0 0 4px !important; padding: 0 !important; color: var(--ink); }
.uas-value p { margin: 0; color: var(--ink-2); line-height: 1.5; font-size: 0.95rem; max-width: 44ch; }

/* Bandeja de seleção: fica visível enquanto se percorre a grelha */
/* O sticky vai no invólucro (stLayoutWrapper): o contentor com a key tem só a altura do conteúdo e nunca teria espaço para "colar". */
[data-testid="stLayoutWrapper"]:has(> [class*="st-key-tray"]) { position: sticky; top: 3.4rem; z-index: 40; }
[class*="st-key-tray"] { background: var(--surface); border: 1px solid var(--brand); border-radius: var(--radius);
  padding: 12px 14px; box-shadow: 0 10px 30px rgba(14, 26, 58, 0.16); max-height: 72vh; overflow-y: auto; }

/* Pesquisas recentes e estado do sistema */
[class*="st-key-recents"] { margin-top: -4px; }
[class*="st-key-recents"] button { border-radius: 999px; font-size: 0.8rem; min-height: 30px; padding: 0 12px; background: transparent; color: #C5D0EC; border: 1px dashed rgba(255,255,255,0.35); }
[class*="st-key-recents"] [data-testid="stHorizontalBlock"] { display: flex !important; flex-wrap: wrap; gap: 8px; }
[class*="st-key-recents"] [data-testid="stColumn"] { flex: 0 0 auto !important; width: auto !important; }
.uas-recents-label { color: #9FB0D6; font-size: 0.82rem; margin: 4px 0 6px; }
.uas-status { display: flex; gap: 8px; align-items: flex-start; font-size: 0.88rem; margin: 6px 0; }
.uas-status i { width: 9px; height: 9px; border-radius: 50%; margin-top: 6px; flex: none; background: var(--line); }
.uas-status i.ok { background: var(--good); } .uas-status i.off { background: var(--rose); } .uas-status i.mid { background: var(--amber); }
.uas-status-d { display: block; color: var(--ink-2); font-size: 0.78rem; line-height: 1.35; }
.uas-sparkwrap { color: var(--brand); margin: 2px 0 0; line-height: 0; }
.uas-spark { max-width: 100%; height: auto; }

/* Rodapé legal */
.uas-footer { display: flex; flex-wrap: wrap; gap: 6px 18px; justify-content: center; margin: 36px 0 8px; padding-top: 16px; border-top: 1px solid var(--line); font-size: 0.85rem; color: var(--ink-2); }
.uas-footer a { color: var(--ink-2); text-decoration: underline; }
.uas-footer a:hover { color: var(--brand); }

/* Maiores lojas */
.uas-sites { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 230px), 1fr)); gap: 10px; margin-top: 10px; }
.uas-site { display: grid; grid-template-columns: auto 1fr; gap: 2px 10px; align-items: center; padding: 10px 12px; border-radius: 12px; border: 1px solid var(--line);
  background: var(--surface); text-decoration: none !important; color: var(--ink) !important; transition: border-color .15s; }
.uas-site:hover { border-color: var(--brand); }
.uas-site.off { opacity: .55; }
.uas-site-rank { grid-row: span 3; font-family: var(--display); font-weight: 800; font-size: 1.2rem; color: var(--ink-2); min-width: 2ch; text-align: right; font-variant-numeric: tabular-nums; }
.uas-site-name { font-weight: 600; line-height: 1.2; }
.uas-site-meta { font-size: 0.78rem; color: var(--ink-2); }
.uas-site .uas-pill { justify-self: start; margin-top: 3px; }

/* Acessibilidade e movimento */
:focus-visible { outline: 3px solid var(--brand) !important; outline-offset: 2px; }
@media (prefers-reduced-motion: reduce) { * { transition: none !important; animation: none !important; scroll-behavior: auto !important; } }

/* Ecrãs pequenos */
@media (max-width: 640px) {
  .uas-top small { display: none; }
  .uas-total { font-size: 1.5rem; }
  [data-testid="stMain"] .block-container { padding-bottom: 5rem; }
}
"""


def build_css(font_base: str = DEFAULT_FONT_BASE) -> str:
    """CSS completo da interface. `font_base`: caminho público onde estão as letras (depende do server.baseUrlPath)."""
    return FONT_FACES.replace("__FONT_BASE__", font_base.rstrip("/")) + _CSS_BODY


CSS = build_css()


def sites_grid_html(items: list[dict]) -> str:
    """Grelha das maiores lojas. items: {rank, name, country, category, href, status ('app'|'link')}.
    O href passa por safe_href; um item sem href válido aparece sem ligação."""
    cells = []
    for it in items:
        href = safe_href(it.get("href"))
        status = ('<span class="uas-pill good">Resultados aqui</span>' if it.get("status") == "app"
                  else '<span class="uas-pill">Abre a pesquisa no site</span>')
        inner = (f'<span class="uas-site-rank">{int(it.get("rank", 0))}</span>'
                 f'<span class="uas-site-name">{esc(it.get("name"))}</span>'
                 f'<span class="uas-site-meta">{esc(it.get("country"))} · {esc(it.get("category"))}</span>{status}')
        if href:
            cells.append(f'<a class="uas-site" href="{esc(href)}" target="_blank" rel="noopener noreferrer nofollow">{inner}</a>')
        else:
            cells.append(f'<span class="uas-site off">{inner}</span>')
    return f'<div class="uas-sites">{"".join(cells)}</div>'


def footer_html(base_url: str, operator: str = "", contact: str = "") -> str:
    """Rodapé com as páginas legais. Sem SITE_BASE_URL (modo local) não há páginas para ligar e devolve ''."""
    base = (base_url or "").rstrip("/")
    if not safe_href(base + "/" if base else None):
        return ""
    links = [("Privacidade", "/privacidade.html"), ("Termos de utilização", "/termos.html"), ("Cookies", "/cookies.html")]
    parts = [f'<a href="{esc(base + path)}" target="_blank" rel="noopener noreferrer">{esc(label)}</a>' for label, path in links]
    if contact and "@" in contact and not any(c in contact for c in ' <>"\n\r'):
        parts.append(f'<a href="mailto:{esc(contact)}">Contacto</a>')
    owner = f"<span>{esc(operator)}</span>" if operator else ""
    return f'<footer class="uas-footer">{owner}{"".join(parts)}</footer>'


def login_html(message: str) -> str:
    return (f'<div class="uas-hero-copy"><h1>Entra para comparar preços sem perder tempo.</h1><p>{esc(message)}</p></div>')


def values_html() -> str:
    items = (("Total real, sem surpresas", "Somamos portes, impostos e alfândega ao preço de cada loja."),
             ("Compra com segurança", "Verificamos o endereço, o certificado e os redirecionamentos antes de abrires a loja."),
             ("Acompanha o preço", "Guarda artigos em pastas e recebe um aviso quando descem ou chegam ao teu preço-alvo."))
    cells = "".join(f'<div class="uas-value"><h3>{esc(t)}</h3><p>{esc(d)}</p></div>' for t, d in items)
    return f'<div class="uas-values">{cells}</div>'


def _read_mark() -> str:
    """O logótipo de frontend/static/brand como <img> com data URI: o Streamlit retira <svg> em linha do HTML, mas aceita imagens."""
    try:
        import base64
        svg = (Path(__file__).parent / "static" / "brand" / "logo-mark.svg").read_bytes()
        return f'<img class="uas-logo" alt="" width="30" height="30" src="data:image/svg+xml;base64,{base64.b64encode(svg).decode()}">'
    except OSError:
        return ""


LOGO_MARK = _read_mark()


def top_html(n_stores: int) -> str:
    return (f'<div class="uas-top"><div class="uas-brand">{LOGO_MARK}<span>Universal<i>.</i>Shopping</span></div>'
            f'<small>{int(n_stores)} lojas ligadas</small></div>')
