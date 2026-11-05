import pytest


@pytest.fixture(autouse=True)
def sem_llm_nas_categorias(monkeypatch):
    """Os testes não dependem do Ollama: sem resposta do LLM, o validador usa as regras."""
    monkeypatch.setattr(
        "backend.agents.group3_logic.validator_agent.classify_titles",
        lambda titles: {},
    )


@pytest.fixture(autouse=True)
def sem_rede_nos_scrapers(monkeypatch, tmp_path):
    """Os testes nunca usam HTTP real nem escrevem na memória de modos de leitura."""
    monkeypatch.setattr("backend.agents.group2_search.base_scraper.HTTP_FIRST", False)
    monkeypatch.setattr("backend.services.fetch_mode.FILE", tmp_path / "fetch_modes.json")
    monkeypatch.setattr("backend.services.fetch_mode._cache", None)


@pytest.fixture(autouse=True)
def cambio_sem_rede(monkeypatch, tmp_path):
    """Taxas de câmbio: nunca vão ao BCE nos testes; usam as de reserva (FALLBACK_RATES)."""
    monkeypatch.setattr("backend.services.currency.FILE", tmp_path / "fx_rates.json")
    monkeypatch.setattr("backend.services.currency._mem", None)
    monkeypatch.setattr("backend.services.currency.refresh", lambda *a, **k: False)
