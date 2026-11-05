"""A base de dados em PostgreSQL de verdade (servidor embutido do pacote `pgserver`). Salta se o pacote não estiver instalado."""
import pytest

pgserver = pytest.importorskip("pgserver")
pytest.importorskip("psycopg")
pytestmark = pytest.mark.slow

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from backend.db import models  # noqa: F401
from backend.db.init_db import ensure_schema
from backend.db.models import PriceHistory, Product
from backend.services.favorites import add_favorite, list_favorites, list_folders, create_folder
from backend.services.privacy import delete_user_data, export_user_data


@pytest.fixture(scope="module")
def engine(tmp_path_factory):
    srv = pgserver.get_server(tmp_path_factory.mktemp("pg"), cleanup_mode="stop")
    uri = srv.get_uri().replace("postgresql://", "postgresql+psycopg://", 1)
    eng = create_engine(uri)
    ensure_schema(eng)
    yield eng
    eng.dispose()
    srv.cleanup()


def test_esquema_criado_e_idempotente(engine):
    ensure_schema(engine)                                                # segunda vez não pode falhar nem duplicar
    with engine.connect() as c:
        tables = {r[0] for r in c.execute(text("select table_name from information_schema.tables where table_schema='public'"))}
    assert {"products", "price_history", "favorites", "favorite_folders", "user_profile", "search_log", "alert_sent"} <= tables


def test_isolamento_entre_contas_em_postgres(engine):
    with Session(engine) as s:
        prod = Product(store="pcdiga", external_id="pg1", title="SSD PG", url="https://www.pcdiga.com/pg1")
        s.add(prod)
        s.flush()
        s.add(PriceHistory(product_id=prod.id, price=10.0, total_cost=10.0))
        s.commit()
        add_favorite(s, "pcdiga", "pg1", "Geral", owner="ana@x.pt")
        assert len(list_favorites(s, owner="ana@x.pt")) == 1
        assert list_favorites(s, owner="bruno@x.pt") == []
        create_folder(s, "Geral", owner="bruno@x.pt")                    # o mesmo nome noutra conta é permitido
        assert [f.name for f in list_folders(s, owner="bruno@x.pt")].count("Geral") == 1


def test_exportar_e_apagar_dados_em_postgres(engine):
    with Session(engine) as s:
        data = export_user_data(s, "ana@x.pt")
        assert [f["titulo"] for f in data["favoritos"]] == ["SSD PG"]
        delete_user_data(s, "ana@x.pt")
        assert list_favorites(s, owner="ana@x.pt") == []
