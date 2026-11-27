"""Limites de utilização: o que impede um utilizador (ou um robô) de esgotar o servidor ou as quotas pagas.

- Janela deslizante por chave (utilizador ou IP): `SlidingWindowLimiter`.
- Pesquisas em simultâneo: cada pesquisa abre browsers e dezenas de pedidos; acima do limite o utilizador espera ou vê "ocupado".
- Orçamento diário por API com quota (SerpApi, eBay...): evita gastar o plano gratuito num só dia.

Tudo em memória, por processo. Serve um único servidor (o caso desta app: um processo Streamlit); com vários
processos/máquinas seria preciso um armazém partilhado (ex.: Redis), e isso fica por fazer."""
import threading
import time
from collections import defaultdict, deque
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from typing import Iterator, Optional

from backend.config import settings


@dataclass(frozen=True)
class Decision:
    ok: bool
    retry_after_s: int = 0
    reason: str = ""


class SlidingWindowLimiter:
    """Deixa passar até `limit` pedidos por chave em cada janela de `window_s` segundos."""

    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._windows: dict[str, float] = {}                 # janela de cada chave (a limpeza respeita a de cada uma)
        self._lock = threading.Lock()

    def check(self, key: str, limit: int, window_s: float, now: Optional[float] = None, record: bool = True) -> Decision:
        now = time.monotonic() if now is None else now
        with self._lock:
            q = self._hits[key]
            self._windows[key] = window_s
            while q and q[0] <= now - window_s:
                q.popleft()
            if limit > 0 and len(q) >= limit:
                return Decision(False, max(1, int(q[0] + window_s - now) + 1), f"{limit} por {int(window_s)} s")
            if record:
                q.append(now)
            if len(self._hits) > 5000:                       # limpeza ocasional de chaves inativas
                for k in [k for k, v in self._hits.items() if not v or v[-1] <= now - self._windows.get(k, window_s)]:
                    del self._hits[k]
                    self._windows.pop(k, None)
            return Decision(True)

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()
            self._windows.clear()


_search_limiter = SlidingWindowLimiter()
_api_limiter = SlidingWindowLimiter()
_action_limiter = SlidingWindowLimiter()


def check_action(owner: str, action: str, now: Optional[float] = None) -> Decision:
    """Limite das ações caras da interface (abrem páginas de lojas, browser, DNS/TLS): por conta e por ação, em 10 minutos."""
    d = _action_limiter.check(f"{action}:{owner}", settings.rate_action_per_10min, 600, now)
    return d if d.ok else Decision(False, d.retry_after_s, "Demasiadas ações seguidas.")


def check_search(owner: str, now: Optional[float] = None) -> Decision:
    """Pode este utilizador pesquisar agora? Aplica o limite por minuto e por hora (conta só se ambos passarem)."""
    per_min = _search_limiter.check(f"min:{owner}", settings.rate_search_per_min, 60, now, record=False)
    if not per_min.ok:
        return Decision(False, per_min.retry_after_s, "Muitas pesquisas seguidas.")
    per_hour = _search_limiter.check(f"hour:{owner}", settings.rate_search_per_hour, 3600, now, record=False)
    if not per_hour.ok:
        return Decision(False, per_hour.retry_after_s, "Limite de pesquisas por hora atingido.")
    _search_limiter.check(f"min:{owner}", settings.rate_search_per_min, 60, now)
    _search_limiter.check(f"hour:{owner}", settings.rate_search_per_hour, 3600, now)
    return Decision(True)


def check_api(ip: str, now: Optional[float] = None) -> Decision:
    return _api_limiter.check(f"api:{ip}", settings.api_rate_per_min, 60, now)


class SearchSlots:
    """Limita as pesquisas em simultâneo. `acquire` espera até `timeout_s`; False = servidor ocupado."""

    def __init__(self, size: int) -> None:
        self._sem = threading.BoundedSemaphore(max(1, size))

    def acquire(self, timeout_s: float = 0.0) -> bool:
        return self._sem.acquire(timeout=timeout_s) if timeout_s > 0 else self._sem.acquire(blocking=False)

    def release(self) -> None:
        self._sem.release()


_slots: Optional[SearchSlots] = None
_slots_lock = threading.Lock()


def search_slots() -> SearchSlots:
    global _slots
    with _slots_lock:
        if _slots is None:
            _slots = SearchSlots(settings.max_concurrent_searches)
        return _slots


@contextmanager
def search_slot(timeout_s: float = 25.0) -> Iterator[bool]:
    """with search_slot() as ok: se ok for False não há vaga (servidor ocupado) e não se deve pesquisar."""
    slots = search_slots()
    got = slots.acquire(timeout_s)
    try:
        yield got
    finally:
        if got:
            slots.release()


class BudgetExceeded(Exception):
    """A API com quota atingiu o limite diário configurado."""


class DailyBudget:
    def __init__(self) -> None:
        self._count: dict[tuple[str, date], int] = defaultdict(int)
        self._lock = threading.Lock()

    def consume(self, name: str, limit: int, today: Optional[date] = None) -> None:
        """Gasta 1 pedido do dia. Levanta BudgetExceeded se o limite já foi atingido. limit <= 0 desliga o limite."""
        if limit <= 0:
            return
        today = today or date.today()
        with self._lock:
            for k in [k for k in self._count if k[1] != today]:      # esquece os dias anteriores
                del self._count[k]
            if self._count[(name, today)] >= limit:
                raise BudgetExceeded(f"Limite diário da API {name} atingido ({limit} pedidos). Volta amanhã.")
            self._count[(name, today)] += 1

    def used(self, name: str, today: Optional[date] = None) -> int:
        return self._count.get((name, today or date.today()), 0)


api_budget = DailyBudget()
