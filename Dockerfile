# Imagem de produção do Universal Shopping (interface Streamlit + tarefas de fundo).
# Construir:  docker compose build        Arrancar:  docker compose up -d
FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    CHROMIUM_NO_SANDBOX=1 \
    PYTHONPATH=/app

WORKDIR /app

# Dependências primeiro (camada em cache enquanto o requirements.txt não mudar).
COPY requirements.txt .
RUN pip install -r requirements.txt \
 && playwright install --with-deps chromium \
 && rm -rf /var/lib/apt/lists/*

# Utilizador sem privilégios: nada do que a app faz precisa de root. O Chromium corre sem sandbox próprio
# (CHROMIUM_NO_SANDBOX=1) porque o isolamento é o do contentor: utilizador não-root, sem capacidades, sem montagens do anfitrião.
RUN useradd --create-home --uid 10001 app \
 && mkdir -p /app/data /app/site/dist \
 && chown -R app:app /app /ms-playwright

COPY --chown=app:app . .
RUN chmod +x /app/scripts/docker_entrypoint.sh

USER app
EXPOSE 8501

# O Streamlit corre em /app (server.baseUrlPath=app): o health fica em /app/_stcore/health.
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8501/app/_stcore/health', timeout=4)"

ENTRYPOINT ["/app/scripts/docker_entrypoint.sh"]
