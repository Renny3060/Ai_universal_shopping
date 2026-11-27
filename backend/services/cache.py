import hashlib
import threading
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import delete
from sqlalchemy.exc import IntegrityError

from backend.config import settings
from backend.db.database import SessionLocal
from backend.db.models import SearchCache


PURGE_EVERY = 200                 # de tantas em tantas gravações apaga as entradas expiradas (a tabela não cresce sem fim)
_writes = 0
_writes_lock = threading.Lock()


def purge_expired(now: Optional[datetime] = None) -> int:
    """Apaga as entradas de cache já expiradas. Devolve quantas."""
    now = now or datetime.now(timezone.utc)
    with SessionLocal() as db:
        n = db.execute(delete(SearchCache).where(SearchCache.expires_at < now)).rowcount or 0
        db.commit()
    return n


def make_key(store: str, query: str) -> str:
    return hashlib.sha256(f"{store}|{query.strip().lower()}".encode()).hexdigest()


def get_cached(key: str) -> Optional[dict]:
    with SessionLocal() as db:
        row = db.query(SearchCache).filter_by(cache_key=key).first()
        if row is None:
            return None
        exp = row.expires_at
        if exp.tzinfo is None:                      # SQLite devolve datas sem fuso
            exp = exp.replace(tzinfo=timezone.utc)
        if exp < datetime.now(timezone.utc):
            return None
        return row.payload


def set_cached(key: str, store: str, payload: dict, ttl_minutes: Optional[int] = None) -> None:
    global _writes
    ttl = ttl_minutes or settings.cache_ttl_minutes
    now = datetime.now(timezone.utc)
    for attempt in (1, 2):
        with SessionLocal() as db:
            row = db.query(SearchCache).filter_by(cache_key=key).first()
            if row is None:
                row = SearchCache(cache_key=key, store=store, payload=payload,
                                  created_at=now, expires_at=now + timedelta(minutes=ttl))
                db.add(row)
            else:
                row.payload = payload
                row.created_at = now
                row.expires_at = now + timedelta(minutes=ttl)
            try:
                db.commit()
                break
            except IntegrityError:                  # outra thread criou a mesma chave entre o SELECT e o INSERT: atualiza essa
                db.rollback()
                if attempt == 2:
                    raise
    with _writes_lock:
        _writes += 1
        due = _writes % PURGE_EVERY == 0
    if due:
        try:
            purge_expired(now)
        except Exception:                           # limpeza é acessória: nunca faz falhar a pesquisa
            pass
