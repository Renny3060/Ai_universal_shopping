import sqlite3
from datetime import datetime, timedelta

import pytest

from scripts import backup as bk


def make_db(path, rows=3):
    con = sqlite3.connect(path)
    con.execute("create table t (id integer primary key, v text)")
    con.executemany("insert into t (v) values (?)", [(f"linha {i}",) for i in range(rows)])
    con.commit()
    con.close()
    return path


def count(path):
    con = sqlite3.connect(path)
    try:
        return con.execute("select count(*) from t").fetchone()[0]
    finally:
        con.close()


def test_cria_copia_valida_com_os_mesmos_dados(tmp_path):
    src = make_db(tmp_path / "shopping.db", 5)
    out = bk.make_backup(src, tmp_path / "b", now=datetime(2026, 11, 4, 3, 0, 0))
    assert out.name == "shopping-20261104-030000.db" and count(out) == 5 and bk.integrity_ok(out)


def test_copia_consistente_com_a_base_a_ser_usada(tmp_path):
    src = make_db(tmp_path / "shopping.db", 2)
    live = sqlite3.connect(src)                                   # ligação aberta e com uma escrita pendente
    live.execute("insert into t (v) values ('nova')")
    live.commit()
    out = bk.make_backup(src, tmp_path / "b")
    assert count(out) == 3
    live.close()


def test_rotacao_guarda_so_as_mais_recentes(tmp_path):
    src = make_db(tmp_path / "shopping.db")
    base = datetime(2026, 11, 1, 3, 0, 0)
    for d in range(6):
        bk.make_backup(src, tmp_path / "b", keep=3, now=base + timedelta(days=d))
    names = sorted(p.name for p in (tmp_path / "b").glob("*.db"))
    assert names == ["shopping-20261104-030000.db", "shopping-20261105-030000.db", "shopping-20261106-030000.db"]


def test_keep_zero_nao_apaga_nada(tmp_path):
    src = make_db(tmp_path / "shopping.db")
    for d in range(3):
        bk.make_backup(src, tmp_path / "b", keep=0, now=datetime(2026, 11, 1 + d))
    assert len(list((tmp_path / "b").glob("*.db"))) == 3


def test_so_apaga_copias_do_proprio_script(tmp_path):
    src = make_db(tmp_path / "shopping.db")
    (tmp_path / "b").mkdir()
    (tmp_path / "b" / "notas-importantes.txt").write_text("não tocar")
    (tmp_path / "b" / "outra.db").write_text("x")
    for d in range(4):
        bk.make_backup(src, tmp_path / "b", keep=1, now=datetime(2026, 11, 1 + d))
    assert (tmp_path / "b" / "notas-importantes.txt").exists() and (tmp_path / "b" / "outra.db").exists()


def test_base_inexistente_e_erro_claro(tmp_path):
    with pytest.raises(bk.BackupError, match="Não existe"):
        bk.make_backup(tmp_path / "nao-existe.db", tmp_path / "b")


def test_ficheiro_que_nao_e_sqlite_nao_deixa_lixo(tmp_path):
    bad = tmp_path / "shopping.db"
    bad.write_text("isto não é uma base de dados")
    with pytest.raises(Exception):
        bk.make_backup(bad, tmp_path / "b")
    assert list((tmp_path / "b").glob("*.db")) == []


def test_url_nao_sqlite_ou_em_memoria():
    for url in ("postgresql://u:p@h/db", "mysql://x", "sqlite://", "sqlite:///:memory:"):
        with pytest.raises(bk.BackupError):
            bk.sqlite_path(url)
    assert bk.sqlite_path("sqlite:///C:/x/y.db").as_posix().endswith("x/y.db")


def test_repor_guarda_a_base_atual_e_valida_a_copia(tmp_path):
    target = make_db(tmp_path / "shopping.db", 2)
    good = bk.make_backup(make_db(tmp_path / "outra.db", 7), tmp_path / "b")
    bk.restore(good, target)
    assert count(target) == 7 and count(tmp_path / "shopping.db.antes-da-reposicao") == 2          # a anterior ficou guardada
    corrupt = tmp_path / "b" / "shopping-corrompida.db"
    corrupt.write_text("lixo")
    with pytest.raises(bk.BackupError):
        bk.restore(corrupt, target)
    assert count(target) == 7                                                                        # nada foi alterado
    with pytest.raises(bk.BackupError):
        bk.restore(tmp_path / "nao-existe.db", target)


def test_main_cria_e_reporta(monkeypatch, tmp_path, capsys):
    src = make_db(tmp_path / "shopping.db")
    monkeypatch.setattr(bk.settings, "database_url", f"sqlite:///{src.as_posix()}")
    monkeypatch.setattr(bk, "DATA_DIR", tmp_path)
    assert bk.main([]) == 0 and "Cópia criada" in capsys.readouterr().out
    assert len(list((tmp_path / "backups").glob("shopping-*.db"))) == 1
    monkeypatch.setattr(bk.settings, "database_url", "postgresql://x/y")
    assert bk.main([]) == 1 and "pg_dump" in capsys.readouterr().err
