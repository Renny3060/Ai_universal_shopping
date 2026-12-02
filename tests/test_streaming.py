"""Streaming: search_all avisa a cada loja que termina (on_items) e a interface mostra os mais baratos até agora."""
import sys
from pathlib import Path

from backend.agents.group2_search import aggregator
from backend.schemas.product import ProductResult

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "frontend"))
import ui  # noqa: E402


def _p(store, n, title, price, url="https://exemplo.pt/p"):
    return ProductResult(store=store, external_id=str(n), title=title, price=price, currency="EUR", url=url)


def test_on_items_recebe_so_os_relevantes_de_cada_loja(monkeypatch):
    por_loja = {
        "_a": [_p("_a", 1, "SSD Kingston 1TB NV2", 50.0), _p("_a", 2, "Cabo HDMI 2m", 5.0)],
        "_b": [_p("_b", 3, "SSD Samsung 1TB 980", 60.0)],
    }

    class Falso:
        def __init__(self, name, cfg):
            self.name = name

        def search(self, term, use_cache=True, max_pages=None):
            return por_loja[self.name]

    monkeypatch.setattr(aggregator, "ConfigurableScraper", Falso)
    for k in por_loja:
        monkeypatch.setitem(aggregator.STORES, k, {})
    vistos = {}
    r, e = aggregator.search_all("ssd 1tb", stores=["_a", "_b"], save=False, use_cache=False, time_budget=30,
                                 on_items=lambda loja, itens: vistos.__setitem__(loja, [i.title for i in itens]))
    assert vistos["_a"] == ["SSD Kingston 1TB NV2"]          # o cabo não passa o filtro de relevância
    assert vistos["_b"] == ["SSD Samsung 1TB 980"]
    assert len(r) == 2


def test_erro_em_on_items_nao_pára_a_pesquisa(monkeypatch):
    class Falso:
        def __init__(self, name, cfg): pass

        def search(self, term, use_cache=True, max_pages=None):
            return [_p("_c", 1, "SSD 1TB", 40.0)]

    monkeypatch.setattr(aggregator, "ConfigurableScraper", Falso)
    monkeypatch.setitem(aggregator.STORES, "_c", {})

    def rebenta(*_a):
        raise RuntimeError("falha na interface")

    r, e = aggregator.search_all("ssd 1tb", stores=["_c"], save=False, use_cache=False, time_budget=30, on_items=rebenta)
    assert len(r) == 1


def test_preview_mostra_mais_baratos_e_escapa_html():
    itens = [_p("loja_x", i, f"Artigo {i}", float(10 + i)) for i in range(12)]
    itens.append(_p("loja_y", 99, "<script>alert(1)</script>", 1.0, url="javascript:alert(1)"))
    h = ui.live_preview_html(itens, limit=8)
    assert h.count("<li>") == 8
    assert "<script>" not in h and "javascript:" not in h
    assert "Loja Y" in h and "Artigo 0" in h and "Artigo 11" not in h
    assert ui.live_preview_html([]) == ""
