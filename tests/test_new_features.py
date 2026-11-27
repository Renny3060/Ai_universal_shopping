import csv
import io
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from backend.agents.group3_logic import relevance_score as rs
from backend.agents.group3_logic.scoring_agent import rank
from backend.agents.group4_output.ui_formatter import CSV_COLUMNS, rows_to_csv
from backend.db import models  # noqa: F401
from backend.db.database import Base
from backend.db.models import Favorite, FavoriteFolder, PriceHistory, Product, SearchCache
from backend.schemas.product import ProductResult
from backend.schemas.ranking import RankedProduct
from backend.services import price_context as pc
from backend.services import search_log as sl
from backend.services import system_status as ss
from backend.services.favorites import favorite_histories


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(bind=engine)
    with Session(engine) as s:
        yield s


# ---------- contexto de preço ----------
def test_poucos_registos_nao_afirmam_nada():
    assert pc.summarize([50, 52], 50).verdict == "unknown" and pc.summarize([], 10).label is None


def test_minimo_historico_abaixo_da_media_acima_e_normal():
    assert pc.summarize([80, 90, 85, 60], 60).verdict == "lowest"
    low = pc.summarize([100, 100, 100, 90], 90)
    assert low.verdict == "lowest"                                    # 90 < todos os outros
    below = pc.summarize([100, 100, 100, 92, 95], 92)
    assert below.verdict == "lowest" or below.verdict == "below_avg"
    b = pc.summarize([100, 100, 100, 100, 90], 100)                   # atual não é o mínimo; média 98: dentro do normal
    assert b.verdict == "normal"
    a = pc.summarize([100, 100, 100, 130], 130)
    assert a.verdict == "above_avg" and a.label == "28% acima da média" or a.label.endswith("acima da média")
    assert pc.summarize([100, 100, 100, 100], 100).verdict == "normal"        # tudo igual: nada a destacar


def test_abaixo_da_media_sem_ser_o_minimo():
    c = pc.summarize([100, 100, 100, 70, 80], 80)           # média 90: 80 está 11% abaixo, mas 70 foi mais baixo
    assert c.verdict == "below_avg" and c.label == "11% abaixo da média"


def test_contexto_a_partir_da_base_de_dados(db):
    now = datetime.now(timezone.utc)
    p = Product(store="pcdiga", external_id="1", title="SSD", url="https://x/1")
    other = Product(store="pcdiga", external_id="2", title="Outro", url="https://x/2")
    db.add_all([p, other])
    db.flush()
    for i, price in enumerate([100, 105, 98, 80]):
        db.add(PriceHistory(product_id=p.id, price=price, total_cost=price, recorded_at=now - timedelta(days=10 - i)))
    db.add(PriceHistory(product_id=other.id, price=5, total_cost=5, recorded_at=now))
    db.commit()
    ctx = pc.contexts_for(db, [("pcdiga", "1", 80.0), ("pcdiga", "2", 5.0), ("pcdiga", "inexistente", 1.0)])
    assert ctx[("pcdiga", "1")].verdict == "lowest" and ctx[("pcdiga", "1")].points == 4
    assert ("pcdiga", "2") in ctx and ctx[("pcdiga", "2")].verdict == "unknown"       # 1 registo só
    assert ("pcdiga", "inexistente") not in ctx and pc.contexts_for(db, []) == {}


# ---------- pesquisas recentes ----------
def test_pesquisas_recentes(db):
    for q in ["rtx 5060", "elden ring", "rtx 5060", "  capacete   moto  "]:
        sl.log_search(db, q, 10)
    assert sl.recent_searches(db) == ["capacete moto", "rtx 5060", "elden ring"]          # repetida sobe; espaços normalizados
    sl.log_search(db, "   ")
    sl.log_search(db, "x" * 100)
    assert "x" * 100 not in sl.recent_searches(db)                                         # longas não são atalhos
    assert sl.clear_searches(db) >= 4 and sl.recent_searches(db) == []


def test_so_guarda_as_ultimas(db):
    for i in range(sl.MAX_KEPT + 10):
        sl.log_search(db, f"pesquisa {i}")
    assert db.query(sl.SearchLog).count() == sl.MAX_KEPT


# ---------- estado do sistema ----------
def _client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


@pytest.fixture(autouse=True)
def _limpa_cache_ollama():
    ss._cache.update(at=0.0, value=None)


def test_ollama_fecha_o_cliente_que_abriu_e_aguenta_json_inesperado(monkeypatch):
    closed = []

    class FakeClient:
        def __init__(self, *a, **k): pass
        def get(self, url):
            return httpx.Response(200, json=["nao", "e", "um", "objeto"], request=httpx.Request("GET", url))
        def close(self): closed.append(1)
    monkeypatch.setattr(ss.httpx, "Client", FakeClient)
    st = ss.ollama_status("http://x", "m", force=True)
    assert st.online is False and closed == [1]


def test_ollama_ligado_com_e_sem_o_modelo():
    ok = ss.ollama_status("http://x", "llama3.1:8b", force=True,
                          client=_client(lambda r: httpx.Response(200, json={"models": [{"name": "llama3.1:8b"}]})))
    assert ok.online and ok.model_ready
    falta = ss.ollama_status("http://x", "llama3.1:8b", force=True,
                             client=_client(lambda r: httpx.Response(200, json={"models": [{"name": "qwen2.5:7b"}]})))
    assert falta.online and not falta.model_ready and "ollama pull llama3.1:8b" in falta.detail


def test_ollama_desligado_e_cache():
    def boom(r):
        raise httpx.ConnectError("recusado")
    off = ss.ollama_status("http://x", "m", force=True, client=_client(boom))
    assert not off.online and "só por regras" in off.detail
    calls = []
    again = ss.ollama_status("http://x", "m", client=_client(lambda r: calls.append(1) or httpx.Response(200, json={"models": []})))
    assert again is off and not calls                                # dentro dos 30 s não volta a perguntar


def test_cache_stats_e_limpeza(db):
    db.add(SearchCache(cache_key="k", store="s", payload={}, expires_at=datetime.now(timezone.utc)))
    db.add(Product(store="a", external_id="1", title="t", url="https://x"))
    db.commit()
    assert ss.cache_stats(db) == {"entries": 1, "products": 1, "price_points": 0}
    assert ss.clear_search_cache(db) == 1 and ss.cache_stats(db)["entries"] == 0 and ss.cache_stats(db)["products"] == 1


# ---------- histórico dos favoritos ----------
def test_historico_dos_favoritos(db):
    now = datetime.now(timezone.utc)
    f = FavoriteFolder(name="Geral")
    p = Product(store="a", external_id="1", title="t", url="https://x")
    db.add_all([f, p])
    db.flush()
    fav = Favorite(folder_id=f.id, product_id=p.id)
    db.add(fav)
    for i, price in enumerate([50, 40, 45]):
        db.add(PriceHistory(product_id=p.id, price=price, total_cost=price, recorded_at=now + timedelta(days=i)))
    db.commit()
    assert favorite_histories(db, [fav.id]) == {fav.id: [50, 40, 45]} and favorite_histories(db, []) == {}


# ---------- relevância ----------
def test_cobertura_das_palavras():
    assert rs.coverage("ELDEN RING Shadow of the Erdtree", "elden ring") == 1.0
    assert rs.coverage("Elden Pintura em Tela", "elden ring") == 0.5
    assert rs.coverage("Cadeira gaming", "elden ring") == 0.0
    assert rs.coverage("qualquer coisa", "elden") is None                 # uma palavra: sem cobertura a medir


def test_marcadores_de_livro_so_quando_o_pedido_nao_os_menciona():
    assert rs.has_marker("ELDEN RING: Distant Tales, Vol. 1", "elden ring")
    assert not rs.has_marker("ELDEN RING: Distant Tales, Vol. 1", "elden ring vol 1")
    assert not rs.has_marker("ELDEN RING Deluxe Edition", "elden ring") and not rs.has_marker("Notebook Asus Vivobook", "notebook asus")
    assert rs.has_marker("Póster Elden Ring 40x60", "elden ring")


def test_penalizacao_e_avisos():
    pts, notes = rs.penalty("Cadeira Vol. 2", "elden ring")
    assert pts == rs.COVERAGE_PENALTY + rs.MARKER_PENALTY and rs.LOW_COVERAGE_WARNING in notes and rs.MARKER_WARNING in notes
    assert rs.penalty("ELDEN RING", "elden ring") == (0.0, []) and rs.penalty("x", "") == (0.0, [])


def _item(title, price, store="s"):
    p = ProductResult(store=store, external_id=title, title=title, url=f"https://{store}.pt/{title}", price=price)
    return RankedProduct(product=p, shipping=0.0, total_cost=price)


def test_ranking_poe_o_jogo_a_frente_do_manga_mais_barato():
    game, manga = _item("ELDEN RING PS5", 50.0), _item("ELDEN RING Distant Tales Vol. 1", 0.49)
    out = rank([manga, game], "best_value", wanted_text="elden ring ps5")
    assert out[0] is game and any("livro" in w for w in manga.warnings)


def test_menor_custo_tambem_poe_os_pouco_relevantes_depois_mas_ordena_cada_grupo_por_preco():
    game, game2 = _item("ELDEN RING PS5", 50.0), _item("ELDEN RING PS5 Deluxe", 60.0)
    manga, manga2 = _item("ELDEN RING Distant Tales Vol. 1", 0.49), _item("ELDEN RING Vol. 2", 0.99)
    out = rank([manga2, game2, manga, game], "cheapest", wanted_text="elden ring ps5")
    assert out == [game, game2, manga, manga2]                       # relevantes primeiro, cada grupo por preço
    assert any("livro" in w for w in manga.warnings) and not game.warnings


def test_sem_pedido_o_ranking_nao_muda():
    a, b = _item("qualquer Vol. 1", 10.0), _item("outra coisa", 20.0)
    rank([a, b], "best_value")
    assert a.warnings == [] and b.warnings == []


# ---------- CSV ----------
def test_csv_para_excel_portugues_e_seguro():
    rows = [{"Loja": "pcdiga", "Título": "SSD 1TB", "Total (€)": 79.9, "Preço (€)": 74.91, "Portes (€)": 4.99, "Entrega (dias)": 3,
             "Vendedor": "=HYPERLINK(\"http://evil\")", "Link": "https://x.pt/a"},
            {"Loja": "x", "Título": "+cmd|' /C calc'!A0", "Total (€)": None, "Vendedor": "Ana\nBlog", "Link": "@x"}]
    text = rows_to_csv(rows)
    parsed = list(csv.reader(io.StringIO(text), delimiter=";"))
    assert parsed[0] == CSV_COLUMNS and len(parsed) == 3 and all(len(r) == len(CSV_COLUMNS) for r in parsed)
    first = dict(zip(CSV_COLUMNS, parsed[1]))
    assert first["Total (€)"] == "79,90" and first["Portes (€)"] == "4,99" and first["Entrega (dias)"] == "3"
    assert first["Vendedor"].startswith("'=") and parsed[2][1].startswith("'+") and parsed[2][-1] == "'@x"     # fórmulas neutralizadas
    assert "\n" not in parsed[2][CSV_COLUMNS.index("Vendedor")]


def test_numeracao_de_volumes_e_artigos_decorativos():
    assert rs.has_marker("Elden Ring : Le chemin vers l'Arbre-Monde T11: 11", "elden ring")
    assert rs.has_marker("ELDEN RING 09. LA SENDA DEL ARBOL AUREO: 9", "elden ring")
    assert rs.has_marker("Rotating acrylic ornament in Elden Ring style", "elden ring")
    assert not rs.has_marker("ELDEN RING Shadow of the Erdtree", "elden ring")
    assert not rs.has_marker("Monitor 27 pol: 144Hz", "monitor 27")                       # ": 144Hz" não termina em número
    assert not rs.has_marker("Elden Ring: 9", "elden ring: 9")                              # o utilizador pediu o número
