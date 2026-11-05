"""Registo de lojas sondadas (data/stores_probed.json): adicionar uma loja nova sem reiniciar a aplicação."""
import json
import threading
from pathlib import Path
from typing import Optional

from backend.agents.group2_search.auto_selectors import store_slug
from backend.agents.group2_search.stores import STORES
from backend.config import DATA_DIR

FILE = DATA_DIR / "stores_probed.json"
_lock = threading.Lock()


def _read(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def add_store(name: str, cfg: dict, path: Optional[Path] = None, stores: Optional[dict] = None) -> str:
    """Grava a loja no ficheiro e no registo em memória. Devolve a chave usada.
    Nunca substitui uma loja que já exista (escrita à mão ou automática): usa outra chave."""
    path = path or FILE
    stores = STORES if stores is None else stores
    with _lock:
        data = _read(path)
        base = store_slug(name) or "loja"
        key, n = base, 2
        while key in stores or key in data:
            key, n = f"{base}_{n}", n + 1
        data[key] = cfg
        path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        stores[key] = cfg
    return key


def remove_store(key: str, path: Optional[Path] = None, stores: Optional[dict] = None) -> bool:
    path = path or FILE
    stores = STORES if stores is None else stores
    with _lock:
        data = _read(path)
        if key not in data:
            return False
        del data[key]
        path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        stores.pop(key, None)
    return True
