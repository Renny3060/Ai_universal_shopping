"""Pesquisas recentes de cada utilizador: permitem repetir uma pesquisa com um clique.

Dados pessoais (o que alguém procura revela interesses): ficam ligados ao dono, são apagados com a conta
(services/privacy.py) e expiram sozinhos passado `search_log_retention_days` (purge_old)."""
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import DateTime, Integer, String, Text, delete, select
from sqlalchemy.orm import Mapped, Session, mapped_column

from backend.db.database import Base
from backend.db.models import LOCAL_OWNER

MAX_KEPT = 50
MAX_TEXT = 4000


class SearchLog(Base):
    __tablename__ = "search_log"

    id: Mapped[int] = mapped_column(primary_key=True)
    owner: Mapped[str] = mapped_column(String(255), default=LOCAL_OWNER, index=True)
    query: Mapped[str] = mapped_column(Text)
    n_results: Mapped[Optional[int]] = mapped_column(Integer, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), index=True)


def log_search(db: Session, query: str, n_results: Optional[int] = None, owner: str = LOCAL_OWNER) -> None:
    """Regista uma pesquisa. Repetir a mesma pesquisa só atualiza a data; cada dono guarda no máximo MAX_KEPT."""
    q = " ".join((query or "").split())[:MAX_TEXT]
    if not q:
        return
    existing = db.scalars(select(SearchLog).where(SearchLog.owner == owner, SearchLog.query == q)).first()
    if existing:
        existing.created_at, existing.n_results = datetime.now(timezone.utc), n_results
    else:
        db.add(SearchLog(owner=owner, query=q, n_results=n_results))
    db.flush()
    old = db.scalars(
        select(SearchLog.id).where(SearchLog.owner == owner).order_by(SearchLog.created_at.desc()).offset(MAX_KEPT)
    ).all()
    if old:
        db.execute(delete(SearchLog).where(SearchLog.id.in_(old)))
    db.commit()


def recent_searches(db: Session, limit: int = 6, max_len: int = 60, owner: str = LOCAL_OWNER) -> list[str]:
    """As últimas pesquisas DESTE dono (mais recente primeiro). Pedidos longos ficam de fora: não cabem num atalho."""
    rows = db.scalars(
        select(SearchLog.query).where(SearchLog.owner == owner).order_by(SearchLog.created_at.desc()).limit(limit * 4)
    ).all()
    return [q for q in rows if len(q) <= max_len][:limit]


def clear_searches(db: Session, owner: str = LOCAL_OWNER) -> int:
    n = db.execute(delete(SearchLog).where(SearchLog.owner == owner)).rowcount or 0
    db.commit()
    return n


def purge_old(db: Session, days: int, now: Optional[datetime] = None) -> int:
    """Apaga pesquisas (de todos os donos) com mais de `days` dias. days <= 0 não apaga nada (retenção desligada)."""
    if days <= 0:
        return 0
    cutoff = (now or datetime.now(timezone.utc)) - timedelta(days=days)
    n = db.execute(delete(SearchLog).where(SearchLog.created_at < cutoff)).rowcount or 0
    db.commit()
    return n
