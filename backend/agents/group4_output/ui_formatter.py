"""Agente 18: converte os resultados em linhas simples para a interface."""
from backend.schemas.ranking import RankedProduct, RejectedProduct
from backend.services.url_safety import check_url
from backend.services.vendor_filter import RISK_LABELS
from backend.agents.group2_search.stores import STORES

CONDITION_LABELS = {"new": "Novo", "refurbished": "Recondicionado", "used": "Usado"}


def to_rows(items: list[RankedProduct]) -> list[dict]:
    rows = []
    for i in items:
        p = i.product
        cfg = STORES.get(p.store, {})
        safe = check_url(p.url, cfg.get("base_url") if not cfg.get("any_domain") else None, cfg.get("extra_domains")).ok
        rows.append({
            "Score": i.score,
            "Total (€)": i.total_cost,
            "Preço (€)": p.price,
            "Portes (€)": i.shipping,
            "Loja": p.store,
            "Envio de": i.ships_from or p.origin_country,
            "Entrega (dias)": i.delivery_days,
            "Digital": bool(cfg.get("digital")),
            "Pouco relevante": any(w.startswith(("Pouco relevante", "Pode ser um livro")) for w in i.warnings),
            "Entrega estimada": bool(i.delivery_estimated),
            "Garantia estimada": bool(i.warranty_estimated),
            "Garantia (meses)": i.warranty_months,
            "Risco vendedor": RISK_LABELS.get(i.vendor_risk or "unknown", "Desconhecido"),
            "Vendedor": p.seller_name,
            "Estado": CONDITION_LABELS.get(p.condition, p.condition),
            "Stock": "Esgotado" if not p.in_stock else ("Confirmado" if i.stock_confirmed else ""),
            "Seguro": "🔒" if safe else "⚠️",
            "Título": p.title,
            "Imagem": p.image_url,
            "Link": p.url,
        })
    return rows


def rejected_rows(items: list[RejectedProduct]) -> list[dict]:
    return [
        {"Motivo": r.reason, "Loja": r.product.store, "Preço (€)": r.product.price, "Título": r.product.title}
        for r in items
    ]


CSV_COLUMNS = ["Loja", "Título", "Total (€)", "Preço (€)", "Portes (€)", "Estado", "Entrega (dias)", "Garantia (meses)",
               "Vendedor", "Risco vendedor", "Score", "Link"]


def _csv_cell(value) -> str:
    """Célula de CSV para Excel em português: vírgula decimal e proteção contra fórmulas.
    Títulos e vendedores vêm de lojas não confiáveis: um valor a começar por = + - @ seria executado como fórmula."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "sim" if value else "não"
    if isinstance(value, float):
        return f"{value:.2f}".replace(".", ",")
    text = str(value).replace("\r", " ").replace("\n", " ")
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t") else text


def rows_to_csv(rows: list[dict]) -> str:
    """CSV (separador ';', para Excel PT) com as colunas principais. Grave com encoding utf-8-sig."""
    import csv
    import io
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";", lineterminator="\r\n")
    w.writerow(CSV_COLUMNS)
    for r in rows:
        w.writerow([_csv_cell(r.get(c)) for c in CSV_COLUMNS])
    return buf.getvalue()
