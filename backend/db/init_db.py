from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError

from backend.config import settings
from backend.db.database import Base, SessionLocal, engine
from backend.db import models  # noqa: F401  (regista as tabelas)
from backend.db.models import FavoriteFolder, UserProfile
from backend.services import notifier, search_log  # noqa: F401  (regista as tabelas das pesquisas recentes e dos alertas enviados)

# Colunas acrescentadas depois da primeira versão. create_all() não altera tabelas existentes,
# por isso são adicionadas aqui (SQLite: ADD COLUMN, sem perder dados).
_OWNER_DDL = "VARCHAR(255) NOT NULL DEFAULT 'local'"      # dados que já existiam passam a pertencer ao utilizador "local"
_NEW_COLUMNS = {
    "user_profile": {
        "postal_code": "VARCHAR(12)",
        "preferences": "JSON",
        "owner": _OWNER_DDL,
    },
    "favorite_folders": {"owner": _OWNER_DDL},
    "search_log": {"owner": _OWNER_DDL},
}


def _folder_name_is_globally_unique(bind) -> bool:
    """True se favorite_folders ainda tem UNIQUE só em `name` (esquema antigo). Lê os PRAGMA do SQLite, porque o
    SQLAlchemy não reflete um UNIQUE escrito na própria coluna (só o índice automático)."""
    if not inspect(bind).has_table("favorite_folders"):
        return False
    with bind.connect() as conn:
        for row in conn.execute(text("PRAGMA index_list(favorite_folders)")).fetchall():
            name, unique = row[1], row[2]
            if not unique:
                continue
            cols = [r[2] for r in conn.execute(text(f'PRAGMA index_info("{name}")')).fetchall()]
            if cols == ["name"]:
                return True
    return False


def _rebuild_favorite_folders(bind) -> None:
    """Troca UNIQUE(name) por UNIQUE(owner, name) (SQLite não altera restrições: reconstrói a tabela).

    Segue o procedimento oficial do SQLite (create new, copy, drop old, rename) com as chaves estrangeiras desligadas,
    para os favoritos que apontam para a tabela não serem apagados em cascata. Tudo numa só transação."""
    raw = bind.raw_connection()
    try:
        raw.isolation_level = None                       # controlo manual da transação
        cur = raw.cursor()
        cur.execute("PRAGMA foreign_keys=OFF")
        cur.execute("BEGIN")
        try:
            cur.execute(
                "CREATE TABLE favorite_folders_new ("
                "id INTEGER NOT NULL, owner VARCHAR(255) NOT NULL DEFAULT 'local', name VARCHAR(100) NOT NULL, "
                "created_at DATETIME NOT NULL, PRIMARY KEY (id), CONSTRAINT uq_folder_owner_name UNIQUE (owner, name))"
            )
            cur.execute("INSERT INTO favorite_folders_new (id, owner, name, created_at) "
                        "SELECT id, owner, name, created_at FROM favorite_folders")
            cur.execute("DROP TABLE favorite_folders")
            cur.execute("ALTER TABLE favorite_folders_new RENAME TO favorite_folders")
            cur.execute("CREATE INDEX ix_favorite_folders_owner ON favorite_folders (owner)")
            bad = cur.execute("PRAGMA foreign_key_check").fetchall()
            if bad:
                raise RuntimeError(f"Migração das pastas deixaria referências partidas: {bad[:3]}")
            cur.execute("COMMIT")
        except Exception:
            cur.execute("ROLLBACK")
            raise
        finally:
            cur.execute("PRAGMA foreign_keys=ON")
    finally:
        raw.close()


def ensure_schema(bind=None) -> list[str]:
    """Cria as tabelas em falta e adapta as antigas (colunas novas, restrições). Seguro de repetir.
    Devolve o que foi alterado (para registo/teste)."""
    bind = bind or engine
    Base.metadata.create_all(bind=bind)
    changed: list[str] = []
    insp = inspect(bind)
    with bind.begin() as conn:
        for table, cols in _NEW_COLUMNS.items():
            if not insp.has_table(table):
                continue
            have = {c["name"] for c in insp.get_columns(table)}
            for name, ddl in cols.items():
                if name not in have:
                    conn.execute(text(f'ALTER TABLE "{table}" ADD COLUMN "{name}" {ddl}'))
                    changed.append(f"{table}.{name}")
        if bind.dialect.name == "sqlite" and insp.has_table("user_profile"):
            conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ix_user_profile_owner_unique ON user_profile (owner)"))
    if bind.dialect.name == "sqlite" and _folder_name_is_globally_unique(bind):
        _rebuild_favorite_folders(bind)
        changed.append("favorite_folders: UNIQUE(name) -> UNIQUE(owner, name)")
    return changed


def init_db() -> None:
    ensure_schema()

    with SessionLocal() as db:
        if db.query(UserProfile).count() == 0:
            db.add(UserProfile(
                country=settings.default_country,
                currency=settings.default_currency,
                excluded_stores=[],
                notification_prefs={"price_drop": True},
            ))
        if db.query(FavoriteFolder).count() == 0:
            db.add_all([FavoriteFolder(name="Geral"), FavoriteFolder(name="Build PC")])
        try:
            db.commit()
        except IntegrityError:
            # Outro processo arrancou ao mesmo tempo e criou os mesmos registos por defeito: os UNIQUE impedem o duplicado.
            db.rollback()

        print("Base de dados criada em:", settings.database_url)


if __name__ == "__main__":
    init_db()
