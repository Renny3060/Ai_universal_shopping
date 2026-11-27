import threading
from datetime import date, timedelta

import httpx
import pytest

from backend.agents.group2_search import official_apis as oa
from backend.agents.group2_search.official_apis import OfficialApiScraper
from backend.config import Settings
from backend.services import limits as lim
from backend.services.limits import BudgetExceeded, DailyBudget, SearchSlots, SlidingWindowLimiter


@pytest.fixture(autouse=True)
def _limpa():
    lim._search_limiter.reset()
    lim._api_limiter.reset()
    lim.api_budget._count.clear()
    lim._slots = None
    yield
    lim._slots = None


# ---------- janela deslizante ----------
def test_deixa_passar_ate_ao_limite_e_depois_recusa_com_tempo_de_espera():
    w = SlidingWindowLimiter()
    assert all(w.check("a", 3, 60, now=t).ok for t in (0, 1, 2))
    d = w.check("a", 3, 60, now=3)
    assert not d.ok and 55 <= d.retry_after_s <= 61
    assert w.check("b", 3, 60, now=3).ok                                   # outra chave não é afetada
    assert w.check("a", 3, 60, now=61).ok                                   # a janela deslizou: o 1.º pedido já saiu


def test_limite_zero_ou_negativo_desliga():
    w = SlidingWindowLimiter()
    assert all(w.check("a", 0, 60, now=i).ok for i in range(50))


def test_check_sem_registar_nao_conta():
    w = SlidingWindowLimiter()
    for _ in range(10):
        assert w.check("a", 1, 60, now=0, record=False).ok
    assert w.check("a", 1, 60, now=0).ok and not w.check("a", 1, 60, now=1).ok


def test_pesquisas_por_minuto_e_por_hora(monkeypatch):
    monkeypatch.setattr(lim.settings, "rate_search_per_min", 2)
    monkeypatch.setattr(lim.settings, "rate_search_per_hour", 3)
    assert lim.check_search("ana", now=0).ok and lim.check_search("ana", now=1).ok
    d = lim.check_search("ana", now=2)
    assert not d.ok and "seguidas" in d.reason
    assert lim.check_search("bruno", now=2).ok                              # cada utilizador tem o seu limite
    assert lim.check_search("ana", now=70).ok                               # passou o minuto: 3.ª da hora
    h = lim.check_search("ana", now=140)
    assert not h.ok and "hora" in h.reason and h.retry_after_s > 3000
    assert lim.check_search("ana", now=3700).ok                             # passou a hora


def test_pesquisa_recusada_nao_gasta_quota(monkeypatch):
    monkeypatch.setattr(lim.settings, "rate_search_per_min", 1)
    monkeypatch.setattr(lim.settings, "rate_search_per_hour", 100)
    assert lim.check_search("x", now=0).ok
    for t in range(1, 20):
        assert not lim.check_search("x", now=t).ok                          # tentativas recusadas...
    assert lim.check_search("x", now=61).ok                                 # ...não prolongam o bloqueio


def test_limite_da_api_por_ip(monkeypatch):
    monkeypatch.setattr(lim.settings, "api_rate_per_min", 2)
    assert lim.check_api("1.2.3.4", now=0).ok and lim.check_api("1.2.3.4", now=1).ok and not lim.check_api("1.2.3.4", now=2).ok
    assert lim.check_api("5.6.7.8", now=2).ok


# ---------- pesquisas em simultâneo ----------
def test_vagas_de_pesquisa():
    s = SearchSlots(2)
    assert s.acquire() and s.acquire() and not s.acquire()
    s.release()
    assert s.acquire()


def test_espera_por_uma_vaga_e_liberta_no_fim(monkeypatch):
    monkeypatch.setattr(lim.settings, "max_concurrent_searches", 1)
    with lim.search_slot(timeout_s=0) as a:
        assert a is True
        with lim.search_slot(timeout_s=0) as b:
            assert b is False                                                # ocupado
    with lim.search_slot(timeout_s=0) as c:
        assert c is True                                                     # libertou ao sair


def test_vaga_liberta_mesmo_com_erro(monkeypatch):
    monkeypatch.setattr(lim.settings, "max_concurrent_searches", 1)
    with pytest.raises(RuntimeError):
        with lim.search_slot(0):
            raise RuntimeError("falhou a pesquisa")
    with lim.search_slot(0) as ok:
        assert ok


def test_varias_threads_nunca_excedem_o_limite(monkeypatch):
    monkeypatch.setattr(lim.settings, "max_concurrent_searches", 2)
    running, peak, lock = [0], [0], threading.Lock()

    def work():
        with lim.search_slot(timeout_s=5) as ok:
            if not ok:
                return
            with lock:
                running[0] += 1
                peak[0] = max(peak[0], running[0])
            threading.Event().wait(0.05)
            with lock:
                running[0] -= 1
    ts = [threading.Thread(target=work) for _ in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert peak[0] <= 2


# ---------- orçamento diário ----------
def test_orcamento_diario():
    b, d = DailyBudget(), date(2026, 11, 4)
    for _ in range(3):
        b.consume("serpapi", 3, today=d)
    with pytest.raises(BudgetExceeded, match="serpapi"):
        b.consume("serpapi", 3, today=d)
    b.consume("serper", 3, today=d)                                          # outra API tem o seu orçamento
    b.consume("serpapi", 3, today=d + timedelta(days=1))                     # no dia seguinte recomeça
    b.consume("etsy", 0, today=d)                                            # 0 = sem limite
    assert b.used("serpapi", today=d) == 0                                   # (dia antigo foi esquecido)


def test_api_paga_respeita_o_orcamento(monkeypatch):
    monkeypatch.setattr(oa.settings, "serpapi_key", "K")
    monkeypatch.setattr(oa.settings, "paid_api_daily_limit", 2)
    monkeypatch.setattr(oa, "get_cached", lambda k: None)
    monkeypatch.setattr(oa, "set_cached", lambda *a, **k: None)
    calls = []
    OfficialApiScraper.transport = httpx.MockTransport(lambda r: calls.append(1) or httpx.Response(200, json={"shopping_results": []}))
    try:
        s = OfficialApiScraper("google_shopping_serpapi", oa.official_stores()["google_shopping_serpapi"])
        s.search("a"), s.search("b")
        with pytest.raises(BudgetExceeded):
            s.search("c")
        assert len(calls) == 2                                               # o 3.º nem chegou a gastar um pedido
    finally:
        OfficialApiScraper.transport = None


def test_api_sem_quota_nao_consome_orcamento(monkeypatch):
    monkeypatch.setattr(oa.settings, "paid_api_daily_limit", 1)
    monkeypatch.setattr(oa, "get_cached", lambda k: None)
    monkeypatch.setattr(oa, "set_cached", lambda *a, **k: None)
    calls = []
    OfficialApiScraper.transport = httpx.MockTransport(lambda r: calls.append(1) or httpx.Response(200, json={"items": []}))
    try:
        s = OfficialApiScraper("steam", oa.official_stores()["steam"])
        for _ in range(5):
            s.search("x")                                                    # Steam é gratuita e sem chave: sem limite diário
        assert len(calls) == 5                                               # nenhum pedido foi recusado (limite diário = 1)
        assert not lim.api_budget._count                                     # e nada foi contado no orçamento
    finally:
        OfficialApiScraper.transport = None


# ---------- configuração de produção ----------
def S(**kw):
    return Settings(_env_file=None, **kw)


def test_em_local_nada_e_obrigatorio():
    assert S().production_problems() == [] and not S().is_production


def test_producao_exige_login_chave_e_dados_legais():
    problems = S(environment="production").production_problems()
    text = " ".join(problems)
    for piece in ("AUTH_REQUIRED", "API_KEY", "OPERATOR_NAME", "RESPECT_ROBOTS", "SCRAPER_USER_AGENT"):       # impedem o arranque
        assert piece in text, piece
    w = " ".join(S(environment="production").production_warnings())
    for piece in ("ALLOWED_EMAILS", "SITE_BASE_URL"):
        assert piece in w, piece
    assert S().production_warnings() == []


def test_producao_bem_configurada_nao_tem_problemas():
    ok = S(environment="production", auth_required=True, api_key="x" * 32, operator_name="Ana Silva", contact_email="a@b.pt", respect_robots=True, scraper_user_agent="T/1.0")
    assert ok.production_problems() == []
    assert S(environment="production", auth_required=True, api_enabled=False, operator_name="A", contact_email="a@b.pt",
             respect_robots=True, scraper_user_agent="T/1.0").production_problems() == []                # API desligada dispensa a chave


def test_ambiente_invalido_e_lista_de_emails():
    with pytest.raises(ValueError):
        S(environment="staging")
    assert S(allowed_emails=" A@x.pt, b@y.pt ,,").allowed_email_set == {"a@x.pt", "b@y.pt"} and S().allowed_email_set == frozenset()


def test_producao_exige_robots_e_identificacao_do_scraper():
    from backend.config import Settings as S
    base = dict(environment="production", auth_required=True, api_enabled=False, operator_name="Ana", contact_email="a@b.pt")
    sem = S(_env_file=None, **base, respect_robots=False, scraper_user_agent="T/1.0").production_problems()
    assert any("RESPECT_ROBOTS" in p for p in sem)
    sem_ua = S(_env_file=None, **base, respect_robots=True).production_problems()
    assert any("SCRAPER_USER_AGENT" in p for p in sem_ua)
    assert S(_env_file=None, **base, respect_robots=True, scraper_user_agent="T/1.0").production_problems() == []


def test_lojas_desligadas_por_configuracao(monkeypatch):
    from backend.config import Settings as S
    assert S(_env_file=None, disabled_stores=" PcDiga, worten ,").disabled_store_set == frozenset({"pcdiga", "worten"})


def test_limpeza_de_chaves_nao_apaga_a_janela_de_uma_hora():
    """A limpeza (acima de 5000 chaves) usava a janela do pedido atual: um pedido de 60 s apagava as chaves
    de 1 hora com 2 minutos, e o limite horário voltava a zero."""
    from backend.services.limits import SlidingWindowLimiter
    lim = SlidingWindowLimiter()
    assert lim.check("hour:a", 1, 3600, now=1000.0).ok
    for i in range(5001):
        lim.check(f"min:{i}", 100, 60, now=1120.0)
    assert not lim.check("hour:a", 1, 3600, now=1130.0).ok
