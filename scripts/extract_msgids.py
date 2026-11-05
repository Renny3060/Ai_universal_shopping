"""Lista os textos traduzíveis do projeto: as chamadas t("...") nos ficheiros da interface, mais as tabelas de etiquetas dinâmicas.

    python -m scripts.extract_msgids          # imprime os textos (um por linha)
É usado pelo teste que garante que não falta nenhuma tradução."""
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCES = ["frontend/app.py", "frontend/ui.py", "backend/agents/group4_output/compare.py"]


def literal_ids(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "t" and node.args:
            arg = node.args[0]
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                out.append(arg.value)
    return out


def dynamic_ids() -> list[str]:
    """Etiquetas que o código só traduz por variável (t(SORT_OPTIONS[k]), t_dyn(...)): vêm dos registos onde estão definidas."""
    import sys
    sys.path.insert(0, str(ROOT))
    sys.path.insert(0, str(ROOT / "frontend"))
    from backend.agents.group2_search.top_sites import CATEGORIES, REGION_LABELS
    from backend.agents.group4_output.filters import SORT_OPTIONS
    from backend.services.vendor_filter import RISK_LABELS
    import auth
    ids = [*SORT_OPTIONS.values(), *CATEGORIES.values(), *REGION_LABELS.values(), *RISK_LABELS.values(), *auth.MESSAGES.values()]
    ids += ["Mais barato", "Melhor valor", "Preço-alvo atualizado.", "Removido dos favoritos.",                       # selos e mensagens de callbacks
            "Score", "Loja", "Envio de", "Entrega (dias)", "Digital", "Pouco relevante", "Entrega estimada", "Garantia estimada",
            "Garantia (meses)", "Risco vendedor", "Vendedor", "Estado", "Seguro", "Título", "Imagem", "Link", "Motivo", "Falha",
            "Tipo", "Origem", "Última pesquisa", "Preço", "Portes", "Impostos", "Total", "Avisos", "Histórico",
            "Total ({moeda})", "Preço ({moeda})", "Portes ({moeda})", "Excluída por ti", "Desativada (falhas seguidas)", "Ativa",
            "automática", "manual", "sem resultados", "não pesquisada", "Alto", "Médio", "Baixo", "Desconhecido",
            "Conta apagada ({fav} favoritos, {pes} pesquisas).", "Cache limpa ({n} pesquisas guardadas)."]
    return ids


def all_ids() -> list[str]:
    seen: dict[str, None] = {}
    for src in SOURCES:
        for i in literal_ids(ROOT / src):
            seen.setdefault(i)
    for i in dynamic_ids():
        seen.setdefault(i)
    return list(seen)


if __name__ == "__main__":
    for i in all_ids():
        print(i)
