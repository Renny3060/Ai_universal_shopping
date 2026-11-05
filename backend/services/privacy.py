"""Direitos do titular dos dados (RGPD): aceder/exportar (art. 15 e 20) e apagar (art. 17).

Os dados pessoais que a app guarda de cada conta são: email (a chave da conta), perfil e preferências, pastas e favoritos
(com notas), histórico de pesquisas e registo dos alertas enviados. Produtos, preços e cache de lojas são públicos e partilhados:
não identificam ninguém e ficam."""
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from backend.db.models import Favorite, FavoriteFolder, UserProfile
from backend.services.notifier import AlertSent
from backend.services.search_log import SearchLog


def _iso(dt) -> str | None:
    return dt.isoformat() if dt else None


def export_user_data(db: Session, owner: str) -> dict[str, Any]:
    """Tudo o que está guardado sobre este dono, num formato legível por máquina (JSON)."""
    profile = db.scalars(select(UserProfile).where(UserProfile.owner == owner)).first()
    folders = list(db.scalars(select(FavoriteFolder).where(FavoriteFolder.owner == owner).order_by(FavoriteFolder.name)))
    favorites = [
        {
            "pasta": f.folder.name, "loja": f.product.store, "titulo": f.product.title, "url": f.product.url,
            "nota": f.note, "preco_alvo": f.target_price, "guardado_em": _iso(f.created_at),
        }
        for f in db.scalars(select(Favorite).join(FavoriteFolder).where(FavoriteFolder.owner == owner).order_by(Favorite.created_at))
    ]
    searches = [
        {"pesquisa": s.query, "resultados": s.n_results, "data": _iso(s.created_at)}
        for s in db.scalars(select(SearchLog).where(SearchLog.owner == owner).order_by(SearchLog.created_at.desc()))
    ]
    alerts = [
        {"tipo": a.kind, "preco": a.price, "enviado_em": _iso(a.sent_at)}
        for a in db.scalars(select(AlertSent).where(AlertSent.owner == owner).order_by(AlertSent.sent_at.desc()))
    ]
    return {
        "conta": owner,
        "exportado_em": datetime.now(timezone.utc).isoformat(),
        "perfil": None if profile is None else {
            "nome": profile.name, "pais": profile.country, "moeda": profile.currency, "codigo_postal": profile.postal_code,
            "lojas_excluidas": list(profile.excluded_stores or []), "preferencias": dict(profile.preferences or {}),
            "criado_em": _iso(profile.created_at),
        },
        "pastas": [f.name for f in folders],
        "favoritos": favorites,
        "pesquisas": searches,
        "alertas_enviados": alerts,
    }


def delete_user_data(db: Session, owner: str) -> dict[str, int]:
    """Apaga TUDO o que está ligado a este dono (irreversível). Devolve quantos registos de cada tipo foram apagados."""
    counts = {
        "favoritos": db.query(Favorite).join(FavoriteFolder).filter(FavoriteFolder.owner == owner).count(),
        "pastas": db.query(FavoriteFolder).filter(FavoriteFolder.owner == owner).count(),
    }
    # Os favoritos saem em cascata ao apagar as pastas (o SQLite precisa das chaves estrangeiras ligadas: apagam-se explicitamente).
    db.execute(delete(Favorite).where(Favorite.folder_id.in_(select(FavoriteFolder.id).where(FavoriteFolder.owner == owner))))
    db.execute(delete(FavoriteFolder).where(FavoriteFolder.owner == owner))
    counts["pesquisas"] = db.execute(delete(SearchLog).where(SearchLog.owner == owner)).rowcount or 0
    counts["alertas_enviados"] = db.execute(delete(AlertSent).where(AlertSent.owner == owner)).rowcount or 0
    counts["perfil"] = db.execute(delete(UserProfile).where(UserProfile.owner == owner)).rowcount or 0
    db.commit()
    return counts
