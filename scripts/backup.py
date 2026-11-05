"""Cópia de segurança da base de dados SQLite, com a app a funcionar (API de backup do SQLite: consistente mesmo com escritas).

Uso:
  python -m scripts.backup                  # cria data/backups/shopping-AAAAMMDD-HHMMSS.db e apaga as mais antigas (guarda 14)
  python -m scripts.backup --keep 30        # guarda as 30 mais recentes
  python -m scripts.backup --restore data/backups/shopping-....db   # repõe uma cópia (pára a app antes!)

Cada cópia é verificada (PRAGMA integrity_check) antes de contar como válida; uma cópia corrompida é apagada e o script falha.
Com PostgreSQL usa pg_dump (ver DEPLOY.md): este script só trata de SQLite.

Cópias de segurança contêm dados pessoais: ficam sujeitas à mesma política de privacidade (conservadas até 30 dias) e devem
ficar noutro disco/máquina (ver DEPLOY.md)."""
import shutil
import sqlite3
import sys
from datetime import datetime
from pathlib import Path
from typing import Optional

from backend.config import DATA_DIR, settings

DEFAULT_KEEP = 14


class BackupError(Exception):
    pass


def sqlite_path(database_url: str) -> Path:
    if not database_url.startswith("sqlite:///"):
        raise BackupError("Este script só trata de SQLite. Para PostgreSQL usa pg_dump (ver DEPLOY.md).")
    raw = database_url[len("sqlite:///"):]
    if not raw or raw == ":memory:":
        raise BackupError("A base de dados está em memória: não há nada para copiar.")
    return Path(raw)


def integrity_ok(path: Path) -> bool:
    try:
        con = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
        try:
            return con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        finally:
            con.close()
    except sqlite3.DatabaseError:
        return False


def make_backup(source: Path, dest_dir: Path, keep: int = DEFAULT_KEEP, now: Optional[datetime] = None) -> Path:
    if not source.exists():
        raise BackupError(f"Não existe a base de dados {source}.")
    dest_dir.mkdir(parents=True, exist_ok=True)
    stamp = (now or datetime.now()).strftime("%Y%m%d-%H%M%S")
    dest = dest_dir / f"shopping-{stamp}.db"
    try:
        src_con = sqlite3.connect(source)
        try:
            dst_con = sqlite3.connect(dest)
            try:
                src_con.backup(dst_con)
            finally:
                dst_con.close()
        finally:
            src_con.close()
    except Exception:
        dest.unlink(missing_ok=True)          # nunca deixar uma cópia parcial: contaria para a rotação e empurraria as boas para fora
        raise
    if not integrity_ok(dest):
        dest.unlink(missing_ok=True)
        raise BackupError("A cópia ficou corrompida e foi apagada. Verifica o disco.")
    prune(dest_dir, keep)
    return dest


def prune(dest_dir: Path, keep: int) -> list[Path]:
    """Apaga as cópias mais antigas, guardando as `keep` mais recentes (pelo nome, que tem a data). keep < 1 não apaga nada."""
    if keep < 1:
        return []
    backups = sorted(dest_dir.glob("shopping-*.db"))
    old = backups[:-keep] if len(backups) > keep else []
    for p in old:
        p.unlink(missing_ok=True)
    return old


def restore(backup: Path, target: Path) -> Path:
    """Repõe uma cópia. Antes guarda a base atual ao lado (.antes-da-reposicao) para não se perder nada."""
    if not backup.exists() or not integrity_ok(backup):
        raise BackupError("A cópia não existe ou está corrompida: nada foi alterado.")
    if target.exists():
        shutil.copy2(target, target.with_suffix(target.suffix + ".antes-da-reposicao"))
    for ext in ("-wal", "-shm"):                                          # ficheiros auxiliares da base antiga
        Path(str(target) + ext).unlink(missing_ok=True)
    shutil.copy2(backup, target)
    return target


def main(argv: list[str]) -> int:
    try:
        src = sqlite_path(settings.database_url)
        if "--restore" in argv:
            path = Path(argv[argv.index("--restore") + 1])
            restore(path, src)
            print(f"Reposto {path} em {src}. Arranca a app e verifica.")
            return 0
        keep = int(argv[argv.index("--keep") + 1]) if "--keep" in argv else DEFAULT_KEEP
        dest = make_backup(src, DATA_DIR / "backups", keep)
        print(f"Cópia criada: {dest} ({dest.stat().st_size // 1024} KB)")
        return 0
    except (BackupError, IndexError, ValueError) as e:
        print(f"ERRO: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
