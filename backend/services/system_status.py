"""Estado do sistema local: Ollama, cache e lojas. Para o painel da barra lateral e para diagnóstico."""
import time
from dataclasses import dataclass
from typing import Optional

import httpx
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from backend.config import settings
from backend.db.models import PriceHistory, Product, SearchCache

_cache: dict = {"at": 0.0, "value": None}
OLLAMA_TTL_S = 30.0


@dataclass(frozen=True)
class OllamaStatus:
    online: bool
    model_ready: bool
    model: str
    detail: str


def ollama_status(base_url: Optional[str] = None, model: Optional[str] = None, force: bool = False,
                  client: Optional[httpx.Client] = None) -> OllamaStatus:
    """Pergunta ao Ollama se está ligado e se o modelo configurado está instalado. Resultado guardado 30 s."""
    now = time.monotonic()
    if not force and _cache["value"] is not None and now - _cache["at"] < OLLAMA_TTL_S:
        return _cache["value"]
    base, wanted = (base_url or settings.ollama_base_url).rstrip("/"), model or settings.ollama_model
    own = client is None
    c = client or httpx.Client(timeout=1.5)
    try:
        resp = c.get(f"{base}/api/tags")
        resp.raise_for_status()
        names = {m.get("name", "") for m in resp.json().get("models", [])}
        ready = any(n == wanted or n.split(":")[0] == wanted.split(":")[0] and ":" not in wanted for n in names)
        status = OllamaStatus(True, ready, wanted,
                              "Ligado." if ready else f"Ligado, mas o modelo {wanted} não está instalado (ollama pull {wanted}).")
    except (httpx.HTTPError, ValueError, OSError, AttributeError, TypeError):      # resposta que não é o JSON esperado conta como desligado
        status = OllamaStatus(False, False, wanted, "Desligado: a pesquisa funciona só por regras (sem interpretação por IA).")
    finally:
        if own:
            c.close()                                     # antes cada verificação (de 30 em 30 s) deixava uma ligação aberta
    _cache["at"], _cache["value"] = now, status
    return status


def cache_stats(db: Session) -> dict:
    return {
        "entries": db.scalar(select(func.count()).select_from(SearchCache)) or 0,
        "products": db.scalar(select(func.count()).select_from(Product)) or 0,
        "price_points": db.scalar(select(func.count()).select_from(PriceHistory)) or 0,
    }


def clear_search_cache(db: Session) -> int:
    """Apaga só a cache de pesquisas (os produtos e o histórico de preços ficam)."""
    n = db.execute(delete(SearchCache)).rowcount or 0
    db.commit()
    return n
