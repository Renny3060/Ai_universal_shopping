"""Memória, por loja, de qual via de leitura funciona (HTTP simples ou browser).

Evita gastar ~1 s por página numa tentativa HTTP que já sabemos que falha (loja com bloqueio ou que só
mostra produtos com JavaScript). Depois de PROBE_AFTER_S volta a tentar, porque as lojas mudam."""
import json
import threading
import time
from pathlib import Path
from typing import Optional

from backend.config import DATA_DIR
from backend.services.atomic_io import write_text_atomic

FILE = DATA_DIR / "fetch_modes.json"
FAILS_TO_SKIP = 3                       # falhas seguidas sem nenhum sucesso -> deixa de tentar HTTP
PROBE_AFTER_S = 7 * 24 * 3600           # e volta a tentar passado uma semana

_lock = threading.Lock()
_cache: Optional[dict] = None


def _load(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _state(path: Path) -> dict:
    """Estado em memória do ficheiro por defeito; outros caminhos (testes) são lidos de cada vez."""
    global _cache
    if path != FILE:
        return _load(path)
    if _cache is None:
        _cache = _load(path)
    return _cache


def _save(path: Path, data: dict) -> None:
    try:
        write_text_atomic(path, json.dumps(data, ensure_ascii=False, indent=1))
    except OSError:
        pass


def should_try_http(store: str, now: Optional[float] = None, path: Optional[Path] = None) -> bool:
    path = path or FILE
    now = time.time() if now is None else now
    with _lock:
        rec = _state(path).get(store)
    if not rec:
        return True
    if rec.get("ok", 0) > 0 or rec.get("fails", 0) < FAILS_TO_SKIP:
        return True
    return now - rec.get("last_fail", 0) > PROBE_AFTER_S       # já passou tempo: tenta de novo


def record(store: str, ok: bool, now: Optional[float] = None, path: Optional[Path] = None) -> None:
    path = path or FILE
    now = time.time() if now is None else now
    with _lock:
        data = _state(path)
        rec = data.setdefault(store, {"ok": 0, "fails": 0, "last_fail": 0})
        if ok:
            rec["ok"] += 1
            rec["fails"] = 0
        else:
            rec["fails"] += 1
            rec["last_fail"] = now
            if rec["fails"] == FAILS_TO_SKIP:
                rec["ok"] = 0               # sucessos antigos já não contam: a loja mudou
        _save(path, data)


def mode_of(store: str, path: Optional[Path] = None) -> str:
    """'http', 'browser' ou 'desconhecido' (para mostrar na interface/diagnóstico)."""
    path = path or FILE
    with _lock:
        rec = _state(path).get(store)
    if not rec:
        return "desconhecido"
    return "http" if rec.get("ok", 0) > 0 or rec.get("fails", 0) < FAILS_TO_SKIP else "browser"
