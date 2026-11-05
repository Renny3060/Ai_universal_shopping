"""Agente 17 (alertas): atualiza os preços dos favoritos de TODAS as contas, mostra os alertas e envia os emails de quem os ativou.

Uso:
  python -m scripts.run_alerts            # uma vez
  python -m scripts.run_alerts --every 60 # a cada 60 minutos (Ctrl+C para parar; é o que corre no contentor "alerts")

Emails só se SMTP estiver configurado (SMTP_HOST, SMTP_FROM...) e só para quem ativou «Receber alertas por email» no perfil."""
import sys
import time

from backend.db.database import SessionLocal
from backend.db.init_db import ensure_schema
from backend.services.alerts import check_alerts
from backend.services.notifier import notify_all, smtp_configured
from backend.services.price_refresh import refresh_favorites


def run_once() -> None:
    with SessionLocal() as db:
        r = refresh_favorites(db, owner=None)                    # None = favoritos de todas as contas (tarefa de fundo)
        print(f"Favoritos verificados: {r['checked']} · preços novos: {r['recorded']} · erros: {len(r['errors'])}")
        for url, why in list(r["errors"].items())[:10]:
            print(f"  ! {url}: {why}")
        print(f"Alertas ativos (todas as contas): {len(check_alerts(db, owner=None))}")
        from backend.config import settings
        from backend.services.notifier import purge_alert_log
        from backend.services.search_log import purge_old
        print(f"Retenção: {purge_old(db, settings.search_log_retention_days)} pesquisas e {purge_alert_log(db)} alertas antigos apagados")
        if smtp_configured():
            sent = notify_all(db)
            print(f"Emails enviados: {sum(sent.values())} alerta(s) para {len(sent)} conta(s)")
        else:
            print("SMTP não configurado: não se enviam emails.")


def main() -> int:
    ensure_schema()
    if "--every" in sys.argv:
        minutes = float(sys.argv[sys.argv.index("--every") + 1])
        while True:
            try:
                run_once()
            except Exception as e:                               # noqa: BLE001 - uma falha não pode parar o ciclo
                print(f"ERRO nesta volta: {type(e).__name__}: {e}")
            try:
                time.sleep(minutes * 60)
            except KeyboardInterrupt:
                return 0
    run_once()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
