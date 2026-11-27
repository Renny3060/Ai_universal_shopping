"""Seletores descobertos automaticamente por loja (data/stores_learned.json).

Quando o scraper lê uma loja sem 'card' configurado e a deteção heurística acerta, guarda aqui os seletores;
nas pesquisas seguintes salta a deteção. Só guarda seletores que já produziram produtos."""
import json
import threading
from pathlib import Path
from typing import Optional

from backend.config import DATA_DIR
from backend.services.atomic_io import write_text_atomic

FILE = DATA_DIR / "stores_learned.json"
KEYS = ("card", "title", "price", "link")
_lock = threading.Lock()


def _read(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def get(store: str, path: Optional[Path] = None) -> Optional[dict]:
    rec = _read(path or FILE).get(store)
    if isinstance(rec, dict) and all(isinstance(rec.get(k), str) and rec[k] for k in KEYS):
        return {k: rec[k] for k in KEYS}
    return None


def save(store: str, selectors: dict, path: Optional[Path] = None) -> None:
    path = path or FILE
    clean = {k: selectors[k] for k in KEYS if isinstance(selectors.get(k), str) and selectors[k]}
    if len(clean) != len(KEYS):
        return
    with _lock:
        data = _read(path)
        if data.get(store) == clean:
            return
        data[store] = clean
        try:
            write_text_atomic(path, json.dumps(data, ensure_ascii=False, indent=1))
        except OSError:
            pass


def forget(store: str, path: Optional[Path] = None) -> bool:
    """Esquece os seletores (a loja mudou de HTML e os guardados deixaram de servir)."""
    path = path or FILE
    with _lock:
        data = _read(path)
        if store not in data:
            return False
        del data[store]
        try:
            write_text_atomic(path, json.dumps(data, ensure_ascii=False, indent=1))
        except OSError:
            return False
    return True
