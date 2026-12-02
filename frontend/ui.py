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

from backend.i18n import NO_DECIMALS, currency, money, t, t_dyn

# As letras são servidas pelo próprio servidor (frontend/static/fonts, licença OFL). Carregá-las do Google Fonts enviaria o IP de
# cada visitante ao Google sem consentimento, o que na UE é um problema de RGPD (há decisões judiciais sobre isto).
FONT_FACES = """
@font-face { font-family: "Bricolage Grotesque"; font-style: normal; font-weight: 500 800; font-display: swap;
  src: url("__FONT_BASE__/bricolage-grotesque.woff2") format("woff2"); }
@font-face { font-family: "Instrument Sans"; font-style: normal; font-weight: 400 600; font-display: swap;
  src: url("__FONT_BASE__/instrument-sans.woff2") format("woff2"); }
"""
DEFAULT_FONT_BASE = "/app/static/fonts"            # onde o Streamlit serve frontend/static (sem server.baseUrlPath)

def condition_label(cond: str) -> str:
    return {"Novo": t("Novo"), "Recondicionado": t("Recondicionado"), "Usado": t("Usado em segunda mão")}.get(cond, cond)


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
    """Valor em EUR mostrado na moeda e no formato da sessão: 1234.5 -> '1 234,50 €' (pt), '€1,234.50' (en), '1.234,50 €' (es)."""
    return money(value)


def md_escape(text) -> str:
    """Texto de uma loja dentro de markdown (st.caption, st.warning...): [x](https://...) ou ![](https://...) não cria ligações nem imagens."""
    import re
    return re.sub(r"([\\`*_{}\[\]()#+!|<>~])", r"\\\1", "" if text is None else str(text))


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
    flag_html = "".join(f'<span class="uas-flag {"best" if f == "Mais barato" else "value"}">{esc(t(f))}</span>' for f in (flags or []))

    if row.get("Digital"):
        ship = f'<span class="uas-ship good">{esc(t("Sem portes"))}</span>'
    elif shipping is None:
        ship = f'<span class="uas-ship warn">{esc(t("Portes por confirmar"))}</span>'
    elif shipping == 0:
        ship = f'<span class="uas-ship good">{esc(t("Portes grátis"))}</span>'
    else:
        ship = f'<span class="uas-ship">{esc(t("+ {valor} de portes", valor=fmt_eur(shipping)))}</span>'

    pills = []
    cond = row.get("Estado")
    if cond and cond != "Novo":
        pills.append(_pill(condition_label(cond), "amber"))
    if row.get("Digital"):
        pills.append(_pill(t("Entrega digital imediata"), "good"))
    elif row.get("Entrega (dias)"):
        days = int(row["Entrega (dias)"])
        pills.append(_pill(t("Entrega típica até {n} dias", n=days) if row.get("Entrega estimada") else t("Entrega até {n} dias", n=days)))
    if row.get("Garantia (meses)") and not row.get("Digital"):
        months = int(row["Garantia (meses)"])
        pills.append(_pill(t("Garantia legal de {n} meses", n=months) if row.get("Garantia estimada") else t("Garantia de {n} meses", n=months)))
    risk = row.get("Risco vendedor")
    if risk == "Alto":
        pills.append(_pill(t("Vendedor de risco alto"), "rose"))
    elif risk == "Médio":
        pills.append(_pill(t("Vendedor de risco médio"), "amber"))
    if row.get("Histórico"):
        pills.insert(0, _pill(row["Histórico"], "good" if row.get("Histórico tom") == "good" else "rose"))
    if row.get("Pouco relevante"):
        pills.insert(0, _pill(t("Pode não ser o que pediste"), "amber"))
    if row.get("Stock") == "Esgotado":
        pills.insert(0, _pill(t("De momento sem stock"), "rose"))
    elif row.get("Stock") == "Confirmado":
        pills.insert(0, _pill(t("Em stock confirmado"), "good"))
    pills.append(_pill(t("Link seguro"), "good") if row.get("Seguro") == "🔒" else _pill(t("Verifica o link antes de comprar"), "rose"))
    seller = row.get("Vendedor")
    seller_html = f'<div class="uas-seller">{esc(t("Vendido por {nome}", nome=seller))}</div>' if seller else ""

    cta = (f'<a class="uas-cta" href="{esc(href)}" target="_blank" rel="noopener noreferrer nofollow sponsored">{esc(t("Ver na loja"))}</a>'
           if href else f'<span class="uas-cta off">{esc(t("Link indisponível"))}</span>')
    restock = f'<div class="uas-break">{esc(t("Vê na loja se podes pedir aviso quando voltar a haver stock."))}</div>' if row.get("Stock") == "Esgotado" else ""
    breakdown = f'<div class="uas-break">{esc(t("Preço {valor}", valor=fmt_eur(price)))}</div>' if price is not None and total is not None and shipping != 0 else ""
    return (
        '<article class="uas-card">'
        f'<div class="uas-media"><span class="uas-ph">{esc(store[:1])}</span>{media}<div class="uas-flags">{flag_html}</div></div>'
        '<div class="uas-body">'
        f'<div class="uas-store">{store}</div>'
        f'<div class="uas-title" role="heading" aria-level="3" title="{title}">{title}</div>'
        f'<div class="uas-price"><span class="uas-total">{esc(fmt_eur(total))}</span>{ship}</div>'
        f"{breakdown}"
        f"{restock}"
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
    label = t("Evolução do preço: de {a} para {b}, mínimo {lo}, máximo {hi}", a=fmt_eur(pts[0]), b=fmt_eur(pts[-1]), lo=fmt_eur(lo), hi=fmt_eur(hi))
    return (f'<svg class="uas-spark" viewBox="0 0 {width} {height}" width="{width}" height="{height}" role="img" aria-label="{esc(label)}">'
            f'<polyline points="{path}" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>'
            f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3" fill="currentColor"/></svg>')


def trend_pct(values: list) -> Optional[float]:
    """Variação (%) desde o 1.º registo; None se não há pelo menos 2 registos."""
    pts = [float(v) for v in (values or []) if isinstance(v, (int, float)) and v > 0]
    if len(pts) < 2 or pts[0] <= 0:
        return None
    return (pts[-1] - pts[0]) / pts[0] * 100


def trend_text(values: list) -> Optional[str]:
    """'12% mais barato desde o 1.º registo' / '5% mais caro...'; None se não há pelo menos 2 registos."""
    pct = trend_pct(values)
    if pct is None:
        return None
    if abs(pct) < 1:
        return t("Preço estável desde o 1.º registo")
    if pct < 0:
        return t("{pct}% mais barato desde o 1.º registo", pct=f"{abs(pct):.0f}")
    return t("{pct}% mais caro desde o 1.º registo", pct=f"{abs(pct):.0f}")


def fav_card_html(fav: dict, history: Optional[list] = None) -> str:
    """Cartão de favorito. fav: {title, store, url, image_url, last_price, target_price, below_target, note, folder}."""
    title, store = esc(fav.get("title")), esc(store_label(fav.get("store", "")))
    href, image = safe_href(fav.get("url")), safe_href(fav.get("image_url"))
    last, target = fav.get("last_price"), fav.get("target_price")
    media = f'<img src="{esc(image)}" alt="" loading="lazy" decoding="async" referrerpolicy="no-referrer">' if image else ""
    pills = []
    if fav.get("below_target"):
        pills.append(_pill(t("No teu preço-alvo"), "good"))
    elif target and last:
        pills.append(_pill(t("Faltam {falta} para o alvo ({alvo})", falta=fmt_eur(last - target), alvo=fmt_eur(target))))
    elif not target:
        pills.append(_pill(t("Sem preço-alvo")))
    trend = trend_text(history or [])
    if trend:
        pct = trend_pct(history or [])
        pills.append(_pill(trend, "" if pct is None or abs(pct) < 1 else ("good" if pct < 0 else "rose")))
    note = f'<div class="uas-seller">{esc(fav.get("note"))}</div>' if fav.get("note") else ""
    cta = (f'<a class="uas-cta" href="{esc(href)}" target="_blank" rel="noopener noreferrer nofollow sponsored">{esc(t("Ver na loja"))}</a>'
           if href else f'<span class="uas-cta off">{esc(t("Link indisponível"))}</span>')
    price = f'<span class="uas-total">{esc(fmt_eur(last))}</span>' if last else f'<span class="uas-ship warn">{esc(t("Sem preço registado"))}</span>'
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
    target = f'<span><b>{int(n_target)}</b> {esc(t("no preço-alvo"))}</span>' if n_target else ""
    return (f'<div class="uas-summary"><span><b>{int(n)}</b> {esc(t("artigo") if n == 1 else t("artigos"))}</span>'
            f'<span>{esc(t("total"))} <b>{esc(fmt_eur(total))}</b></span>{target}</div>')


def status_line_html(label: str, ok: Optional[bool], detail: str = "") -> str:
    tone = {True: "ok", False: "off", None: "mid"}[ok]
    extra = f'<span class="uas-status-d">{esc(detail)}</span>' if detail else ""
    return f'<div class="uas-status"><i class="{tone}"></i><span><b>{esc(label)}</b>{extra}</span></div>'


def hero_html(n_stores: int, n_countries: int) -> str:
    return (
        '<div class="uas-hero-copy">'
        f'<h1>{esc(t("Compra ao preço certo, com portes e garantia já contados."))}</h1>'
        f'<p>{esc(t("Pesquisamos {lojas} lojas de {paises} países ao mesmo tempo e mostramos o total real: preço, portes, impostos e prazo de entrega.", lojas=int(n_stores), paises=int(n_countries)))}</p></div>'
    )


def summary_html(n_items: int, n_stores: int, cheapest: Optional[float]) -> str:
    from_price = f' <span>{esc(t("desde"))} <b>{esc(fmt_eur(cheapest))}</b></span>' if cheapest is not None else ""
    return (f'<div class="uas-summary"><span><b>{int(n_items)}</b> {esc(t("artigos"))}</span>'
            f'<span>{esc(t("em"))} <b>{int(n_stores)}</b> {esc(t("lojas"))}</span>{from_price}</div>')


def live_preview_html(items: list, limit: int = 8) -> str:
    """Resultados provisórios enquanto as lojas ainda respondem: os `limit` mais baratos, sem LLM nem ordenação final.
    `items` são ProductResult (store, title, price, url)."""
    if not items:
        return ""
    cheapest = sorted(items, key=lambda r: r.price)[:limit]
    rows = []
    for r in cheapest:
        title = esc(r.title if len(r.title) <= 90 else r.title[:87] + "...")
        href = safe_href(r.url)
        name = f'<a href="{esc(href)}" target="_blank" rel="noopener noreferrer">{title}</a>' if href else title
        rows.append(f'<li><span class="uas-live-price">{esc(fmt_eur(r.price))}</span>'
                    f'<span class="uas-live-title">{name}</span><span class="uas-live-store">{esc(store_label(r.store))}</span></li>')
    more = len(items) - len(cheapest)
    tail = f'<div class="uas-live-more">{esc(t("e mais {n} artigos a chegar", n=more))}</div>' if more > 0 else ""
    return (f'<div class="uas-live"><div class="uas-live-head">{esc(t("Primeiros resultados (ainda por validar)"))}</div>'
            f'<ul>{"".join(rows)}</ul>{tail}</div>')


_CSS_BODY = """

.uas-live { border: 1px solid var(--line); border-radius: var(--radius); background: var(--surface); padding: 10px 14px; margin: 8px 0; }
.uas-live-head { color: var(--ink-2); font-size: 0.82rem; margin-bottom: 6px; }
.uas-live ul { list-style: none; margin: 0; padding: 0; }
.uas-live li { display: grid; grid-template-columns: 6.5rem 1fr auto; gap: 10px; align-items: baseline; padding: 3px 0; border-top: 1px solid var(--line); }
.uas-live li:first-child { border-top: 0; }
.uas-live-price { background: var(--tag); color: var(--tag-ink); font-family: var(--display); font-weight: 700; padding: 1px 8px; border-radius: 4px; text-align: right; }
.uas-live-title a { color: var(--ink); text-decoration: none; }
.uas-live-store, .uas-live-more { color: var(--ink-2); font-size: 0.8rem; }
@media (max-width: 640px) { .uas-live li { grid-template-columns: 5.5rem 1fr; } .uas-live-store { display: none; } }

/* Identidade: etiqueta de preço de prateleira. O preço é a única peça amarela da página; o resto é tinta
   verde-escura sobre papel claro, sem sombras nem gradientes. Verde-garrafa para as ações. */
:root {
  --ink: #16201B; --ink-2: #56625B; --bg: #EDF0EB; --surface: #FFFFFF; --line: #D3D9D2; --line-2: #AEB8AF;
  --brand: #1E6B4F; --brand-ink: #FFFFFF; --tag: #FFD43B; --tag-ink: #16201B;
  --good: #1E6B4F; --good-bg: #E1EFE7; --amber: #8A5A00; --amber-bg: #FFF2CC; --rose: #A8283E; --rose-bg: #FBE4E8;
  --radius: 8px;
  --display: "Bricolage Grotesque", "Segoe UI", system-ui, sans-serif;
  --text: "Instrument Sans", "Segoe UI", system-ui, sans-serif;
}
@media (prefers-color-scheme: dark) {
  :root {
    --ink: #E6ECE7; --ink-2: #9DAAA2; --bg: #111814; --surface: #19221D; --line: #2C3831; --line-2: #45534A;
    --brand: #5FC79A; --brand-ink: #0D1611; --good: #6FD3A6; --good-bg: #173527;
    --amber: #F5C565; --amber-bg: #3A2D0D; --rose: #F08A9B; --rose-bg: #401A22;
  }
}

[data-testid="stApp"] { font-family: var(--text); background: var(--bg); }
[data-testid="stMain"] .block-container { max-width: 1240px; padding: 3.6rem clamp(16px, 3vw, 32px) 4rem; }   /* 3.6rem: abaixo da barra fixa do Streamlit */
[data-testid="stMain"] h1, [data-testid="stMain"] h2, [data-testid="stMain"] h3 { font-family: var(--display); letter-spacing: -0.015em; }

/* Barra de topo */
.uas-top { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 4px 0 16px; border-bottom: 1px solid var(--line); margin-bottom: 22px; }
.uas-brand { display: inline-flex; align-items: center; gap: .5rem; font-family: var(--display); font-weight: 800; font-size: 1.2rem; color: var(--ink); letter-spacing: -0.02em; }
.uas-brand i { font-style: normal; color: var(--brand); }
.uas-top small { color: var(--ink-2); font-size: 0.85rem; }

/* Cabeçalho de pesquisa: sem bloco escuro; o campo de pesquisa é a peça principal */
[class*="st-key-hero"] { background: transparent; border: 0; padding: 0 0 8px; gap: 0.75rem; }
.uas-hero-copy h1 { color: var(--ink) !important; font-size: clamp(1.6rem, 3.6vw, 2.4rem); line-height: 1.1; margin: 0 0 0.4rem; max-width: 24ch; font-weight: 800; padding: 0 !important; }
.uas-hero-copy p { color: var(--ink-2); max-width: 60ch; margin: 0 0 0.4rem; font-size: 1rem; line-height: 1.55; }
[class*="st-key-hero"] textarea { font-size: 1.08rem; border-radius: 6px; min-height: 84px; background: var(--surface); color: var(--ink); }
[class*="st-key-hero"] [data-baseweb="textarea"], [class*="st-key-hero"] [data-baseweb="base-input"] { border-color: var(--ink) !important; border-width: 2px !important; border-radius: 8px; background: var(--surface); }
[class*="st-key-hero"] [data-baseweb="textarea"]:focus-within { border-color: var(--brand) !important; }
[class*="st-key-hero"] textarea::placeholder { color: var(--ink-2); }
[class*="st-key-hero"] label, [class*="st-key-hero"] [data-testid="stWidgetLabel"] { color: var(--ink-2); }
[class*="st-key-hero"] button[data-testid="stBaseButton-primary"],
[class*="st-key-hero"] button[data-testid="stBaseButton-primaryFormSubmit"] { background: var(--brand); color: var(--brand-ink); border: 0; font-weight: 600; font-size: 1rem; min-height: 46px; border-radius: 8px; width: 100%; }
[class*="st-key-chips"] button { border-radius: 6px; font-size: 0.85rem; padding: 2px 12px; min-height: 32px; background: var(--surface); color: var(--ink); border: 1px solid var(--line-2); }
[class*="st-key-chips"] button:hover { border-color: var(--ink); color: var(--ink); }

/* Botões e separadores */
button[data-testid="stBaseButton-primary"] { background: var(--brand); color: var(--brand-ink); border: 0; font-weight: 600; border-radius: 8px; }
button[data-testid="stBaseButton-secondary"] { border-radius: 8px; border-color: var(--line-2); }
[data-baseweb="tab-list"] { gap: 4px; border-bottom: 1px solid var(--line); }
[data-baseweb="tab"] { font-family: var(--display); font-weight: 700; padding-inline: 12px; }

/* Grelha responsiva: as colunas do Streamlit passam a grelha que se ajusta à largura do ecrã */
[data-testid="stMain"] [data-testid="stHorizontalBlock"] {
  display: grid !important; grid-template-columns: repeat(auto-fill, minmax(min(100%, 270px), 1fr)); gap: 1rem; align-items: stretch;
}
[data-testid="stMain"] [data-testid="stColumn"] { width: auto !important; min-width: 0 !important; flex: none !important; }

/* Resumo e barra de ferramentas */
.uas-summary { display: flex; flex-wrap: wrap; gap: 6px 18px; align-items: baseline; color: var(--ink-2); font-size: 0.95rem; padding: 6px 2px; }
.uas-summary b { color: var(--ink); font-family: var(--display); font-size: 1.15rem; }

/* Cartão de produto */
[class*="st-key-card-"] { border: 1px solid var(--line); background: var(--surface); border-radius: var(--radius); padding: 0; gap: 0; overflow: hidden; }
[class*="st-key-card-"]:hover { border-color: var(--ink); }
[class*="st-key-card-"] [data-testid="stCheckbox"] { padding: 6px 14px 14px; }
[class*="st-key-card-"] [data-testid="stElementContainer"]:has([data-testid="stCheckbox"]) { width: 100%; border-top: 1px solid var(--line); }
[class*="st-key-card-"] [data-testid="stMarkdownContainer"] p { margin: 0; }
[class*="st-key-card-"] [data-testid="stMarkdown"], [class*="st-key-card-"] [data-testid="stMarkdownContainer"] { margin-bottom: 0 !important; }
[class*="st-key-card-"] [data-testid="stVerticalBlock"] { gap: 0; }
.uas-card { display: flex; flex-direction: column; }
.uas-media { position: relative; aspect-ratio: 4 / 3; background: #FFFFFF; display: grid; place-items: center; border-bottom: 1px solid var(--line); }
.uas-media img { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: contain; padding: 10px; background: #FFFFFF; }
.uas-ph { font-family: var(--display); font-weight: 800; font-size: 3rem; color: #D3D9D2; }
.uas-flags { position: absolute; top: 8px; left: 8px; display: flex; flex-wrap: wrap; gap: 6px; z-index: 2; }
.uas-flag { font-size: 0.76rem; font-weight: 600; padding: 2px 8px; border-radius: 4px; background: #16201B; color: #FFFFFF; }
.uas-flag.best { background: #16201B; }
.uas-flag.value { background: #1E6B4F; }
.uas-body { display: flex; flex-direction: column; gap: 6px; padding: 12px 14px 14px; }
.uas-store { font-size: 0.82rem; color: var(--ink-2); font-weight: 600; }
.uas-title { font-family: var(--text) !important; font-size: 0.97rem !important; font-weight: 600; line-height: 1.3 !important; margin: 0 !important; padding: 0 !important; color: var(--ink);
  display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; min-height: 2.6em; max-height: 2.6em; }
.uas-price { display: flex; align-items: center; flex-wrap: wrap; gap: 6px 10px; margin: 4px 0 2px; }
/* A etiqueta de prateleira: amarela, com o recorte à esquerda. É o único elemento amarelo da página. */
.uas-total { display: inline-block; font-family: var(--display); font-weight: 800; font-size: 1.5rem; line-height: 1; letter-spacing: -0.02em;
  color: var(--tag-ink); background: var(--tag); padding: 7px 12px 7px 20px; border-radius: 0 4px 4px 0;
  clip-path: polygon(11px 0, 100% 0, 100% 100%, 11px 100%, 0 50%); font-variant-numeric: tabular-nums; }
.uas-ship { font-size: 0.82rem; color: var(--ink-2); }
.uas-ship.good { color: var(--good); font-weight: 600; }
.uas-ship.warn { color: var(--amber); font-weight: 500; }
.uas-break { font-size: 0.8rem; color: var(--ink-2); margin-top: -4px; font-variant-numeric: tabular-nums; }
.uas-pills { display: flex; flex-wrap: wrap; gap: 5px; margin-top: 2px; }
.uas-pill { font-size: 0.75rem; padding: 2px 7px; border-radius: 4px; background: transparent; color: var(--ink-2); border: 1px solid var(--line); }
.uas-pill.good { background: var(--good-bg); color: var(--good); border-color: transparent; }
.uas-pill.amber { background: var(--amber-bg); color: var(--amber); border-color: transparent; }
.uas-pill.rose { background: var(--rose-bg); color: var(--rose); border-color: transparent; }
.uas-seller { font-size: 0.78rem; color: var(--ink-2); }
.uas-cta { display: block; text-align: center; margin-top: 8px; padding: 9px 12px; border-radius: 6px; background: transparent; color: var(--ink) !important;
  border: 1.5px solid var(--ink); font-weight: 600; text-decoration: none !important; }
.uas-cta:hover { background: var(--ink); color: var(--surface) !important; }
.uas-cta.off { background: var(--line); color: var(--ink-2) !important; }

/* Exemplos de pesquisa: linha de etiquetas, não grelha */
[class*="st-key-chips"] [data-testid="stHorizontalBlock"] { display: flex !important; flex-wrap: wrap; gap: 8px; }
[class*="st-key-chips"] [data-testid="stColumn"] { flex: 0 0 auto !important; width: auto !important; }

/* Pontos fortes (antes da primeira pesquisa) */
.uas-values { display: grid; grid-template-columns: repeat(auto-fit, minmax(240px, 1fr)); gap: 24px; margin: 28px 0 8px; }
.uas-value { padding: 12px 0 0; border-top: 2px solid var(--ink); }
.uas-value h3 { font-size: 1.05rem !important; margin: 0 0 4px !important; padding: 0 !important; color: var(--ink); }
.uas-value p { margin: 0; color: var(--ink-2); line-height: 1.5; font-size: 0.95rem; max-width: 44ch; }

/* Bandeja de seleção: fica visível enquanto se percorre a grelha */
/* O sticky vai no invólucro (stLayoutWrapper): o contentor com a key tem só a altura do conteúdo e nunca teria espaço para "colar". */
[data-testid="stLayoutWrapper"]:has(> [class*="st-key-tray"]) { position: sticky; top: 3.4rem; z-index: 40; }
[class*="st-key-tray"] { background: var(--surface); border: 2px solid var(--ink); border-radius: var(--radius);
  padding: 12px 14px; max-height: 72vh; overflow-y: auto; }

/* Pesquisas recentes e estado do sistema */
[class*="st-key-recents"] { margin-top: -4px; }
[class*="st-key-recents"] button { border-radius: 6px; font-size: 0.8rem; min-height: 30px; padding: 0 10px; background: transparent; color: var(--ink-2); border: 1px dashed var(--line-2); }
[class*="st-key-recents"] [data-testid="stHorizontalBlock"] { display: flex !important; flex-wrap: wrap; gap: 8px; }
[class*="st-key-recents"] [data-testid="stColumn"] { flex: 0 0 auto !important; width: auto !important; }
.uas-recents-label { color: var(--ink-2); font-size: 0.82rem; margin: 4px 0 6px; }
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
.uas-site { display: grid; grid-template-columns: auto 1fr; gap: 2px 10px; align-items: center; padding: 10px 12px; border-radius: var(--radius); border: 1px solid var(--line);
  background: var(--surface); text-decoration: none !important; color: var(--ink) !important; }
.uas-site:hover { border-color: var(--ink); }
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
  .uas-total { font-size: 1.35rem; }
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
        status = (f'<span class="uas-pill good">{esc(t("Resultados aqui"))}</span>' if it.get("status") == "app"
                  else f'<span class="uas-pill">{esc(t("Abre a pesquisa no site"))}</span>')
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
    links = [(t("Privacidade"), "/privacidade.html"), (t("Termos de utilização"), "/termos.html"), (t("Cookies"), "/cookies.html")]
    parts = [f'<a href="{esc(base + path)}" target="_blank" rel="noopener noreferrer">{esc(label)}</a>' for label, path in links]
    if contact and "@" in contact and not any(c in contact for c in ' <>"\n\r'):
        parts.append(f'<a href="mailto:{esc(contact)}">{esc(t("Contacto"))}</a>')
    owner = f"<span>{esc(operator)}</span>" if operator else ""
    return f'<footer class="uas-footer">{owner}{"".join(parts)}</footer>'


def login_html(message: str) -> str:
    return (f'<div class="uas-hero-copy"><h1>{esc(t("Entra para comparar preços sem perder tempo."))}</h1><p>{esc(t(message))}</p></div>')


def values_html() -> str:
    items = ((t("Total real, sem surpresas"), t("Somamos portes, impostos e alfândega ao preço de cada loja.")),
             (t("Compra com segurança"), t("Verificamos o endereço, o certificado e os redirecionamentos antes de abrires a loja.")),
             (t("Acompanha o preço"), t("Guarda artigos em pastas e recebe um aviso quando descem ou chegam ao teu preço-alvo.")))
    cells = "".join(f'<div class="uas-value"><h3>{esc(title)}</h3><p>{esc(text)}</p></div>' for title, text in items)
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
            f'<small>{esc(t("{n} lojas ligadas", n=int(n_stores)))}</small></div>')


# ---------- tabelas (pandas) na moeda e na língua da sessão ----------
_MONEY_COLUMNS = {"Total (€)": "Total ({moeda})", "Preço (€)": "Preço ({moeda})", "Portes (€)": "Portes ({moeda})"}


def _translate_cells(series, fn):
    return series.map(lambda v: fn(v) if isinstance(v, str) and v else v)


def table_frame(rows: list[dict], rate: float, sym: str):
    """Linhas de ui_formatter.to_rows -> (DataFrame para mostrar, {coluna: formato} das colunas de dinheiro).
    Os valores internos são EUR: aqui convertem-se para a moeda da sessão e traduzem-se cabeçalhos e etiquetas."""
    import pandas as pd
    df = pd.DataFrame(rows)
    digits = 0 if currency() in NO_DECIMALS else 2
    fmts: dict[str, str] = {}
    for src, label in _MONEY_COLUMNS.items():
        if src in df:
            df[src] = (df[src] * rate).round(digits)
            fmts[t(label, moeda=sym)] = f"%.{digits}f {sym}"
    for col in ("Estado", "Risco vendedor"):
        if col in df:
            df[col] = _translate_cells(df[col], lambda v: condition_label(v) if col == "Estado" else t(v))
    df = df.rename(columns={c: (t(_MONEY_COLUMNS[c], moeda=sym) if c in _MONEY_COLUMNS else t(c)) for c in df.columns})
    return df, fmts


def rejected_frame(rows: list[dict], rate: float, sym: str):
    import pandas as pd
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    digits = 0 if currency() in NO_DECIMALS else 2
    if "Preço (€)" in df:
        df["Preço (€)"] = (df["Preço (€)"] * rate).round(digits)
    if "Motivo" in df:
        df["Motivo"] = _translate_cells(df["Motivo"], t_dyn)
    return df.rename(columns={c: (t(_MONEY_COLUMNS[c], moeda=sym) if c in _MONEY_COLUMNS else t(c)) for c in df.columns})


def store_frame(rows: list[dict]):
    import pandas as pd
    df = pd.DataFrame(rows)
    for col in ("Estado", "Origem", "Última pesquisa"):
        if col in df:
            df[col] = _translate_cells(df[col], t_dyn)
    return df.rename(columns={c: t(c) for c in df.columns})
