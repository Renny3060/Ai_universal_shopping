from backend.agents.group2_search import aggregator
from backend.agents.group2_search.aggregator import relax_terms
from backend.schemas.product import ProductResult


def test_tira_especificacoes_por_niveis():
    assert relax_terms("portatil gaming asus 16gb rtx 4060") == ["portatil asus rtx 4060", "portatil asus"]


def test_termo_curto_nao_recua():
    assert relax_terms("asus tuf") == []


def test_mantem_modelo_no_primeiro_nivel():
    assert relax_terms("iphone 15 pro 256gb preto") == ["iphone 15 pro"]


def test_loja_vazia_repete_com_termo_curto(monkeypatch):
    chamados = []

    class Falso:
        def __init__(self, name, cfg): pass

        def search(self, term, use_cache=True, max_pages=None):
            chamados.append(term)
            return [] if "rtx" in term else [ProductResult(
                store="_loja_teste", external_id="1", title="Portatil Gaming ASUS TUF 16GB RTX 4060",
                price=900.0, currency="EUR", url="https://exemplo.pt/p/1")]

    monkeypatch.setattr(aggregator, "ConfigurableScraper", Falso)
    monkeypatch.setitem(aggregator.STORES, "_loja_teste", {})
    r, e = aggregator.search_all("portatil gaming asus 16gb rtx 4060", stores=["_loja_teste"],
                                 save=False, use_cache=False, time_budget=30)
    assert len(r) == 1 and "_loja_teste" not in e
    assert chamados[0] == "portatil gaming asus 16gb rtx 4060" and chamados[-1] == "portatil asus"
