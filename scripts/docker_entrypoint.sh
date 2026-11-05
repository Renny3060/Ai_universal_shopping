#!/bin/sh
# Arranque do contentor da app: gera o site público (e falha logo se faltarem dados legais) e depois a interface.
set -e

# Falha cedo, com mensagem clara, em vez de publicar páginas legais com marcas por preencher.
python -m scripts.build_site

exec streamlit run frontend/app.py \
  --server.address 0.0.0.0 \
  --server.port 8501 \
  --server.baseUrlPath app \
  --server.headless true \
  --server.enableXsrfProtection true \
  --server.enableCORS false \
  --browser.gatherUsageStats false
