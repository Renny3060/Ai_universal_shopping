"""API FastAPI (administração e integrações). Arranque:  uvicorn backend.main:app --port 8000

A API trabalha sempre sobre os dados do dono "local" e NÃO é para utilizadores finais do site (esses usam a interface, que
tem login). Em produção exige a cabeçalho X-API-Key, aplica limite de pedidos por IP e esconde a documentação interativa."""
import secrets
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

from backend.api import favorites, profile, search, security, stores
from backend.config import settings
from backend.db.init_db import ensure_schema
from backend.services.limits import check_api

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}


def require_api_key(x_api_key: str | None = Header(default=None)) -> None:
    """Sem API_KEY configurada a API fica aberta (só aceitável em modo local). Com chave, compara em tempo constante."""
    if not settings.api_key:
        return
    if not x_api_key or not secrets.compare_digest(x_api_key.encode(), settings.api_key.encode()):
        raise HTTPException(status_code=401, detail="Chave de API em falta ou inválida.", headers={"WWW-Authenticate": "ApiKey"})


def client_ip(request: Request) -> str:
    """IP do cliente. Só confia em X-Forwarded-For atrás de um proxy teu (TRUST_PROXY=true); senão qualquer pessoa o podia falsificar."""
    if settings.trust_proxy:
        forwarded = request.headers.get("x-forwarded-for", "")
        if forwarded:
            return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "desconhecido"


class GuardMiddleware(BaseHTTPMiddleware):
    """Limite de pedidos por IP e cabeçalhos de segurança em todas as respostas."""

    async def dispatch(self, request: Request, call_next):
        if request.url.path != "/health":
            decision = check_api(client_ip(request))
            if not decision.ok:
                return JSONResponse({"detail": "Demasiados pedidos."}, status_code=429,
                                    headers={**SECURITY_HEADERS, "Retry-After": str(decision.retry_after_s)})
        response = await call_next(request)
        for k, v in SECURITY_HEADERS.items():
            response.headers.setdefault(k, v)
        return response


@asynccontextmanager
async def lifespan(_: FastAPI):
    if settings.is_production and settings.api_enabled and not settings.api_key:
        raise RuntimeError("API_KEY é obrigatória em produção (ou API_ENABLED=false).")
    ensure_schema()
    yield


def create_app() -> FastAPI:
    prod = settings.is_production
    app = FastAPI(
        title="Universal AI Shopping", version="1.0.0", lifespan=lifespan,
        docs_url=None if prod else "/docs", redoc_url=None if prod else "/redoc", openapi_url=None if prod else "/openapi.json",
    )
    app.add_middleware(GuardMiddleware)
    # Defesa contra "DNS rebinding": um site malicioso faz o seu domínio apontar para 127.0.0.1 e lê a API local com o browser da vítima.
    # Só se aceitam pedidos cujo cabeçalho Host seja um destes nomes (em produção: o domínio do site).
    hosts = ["localhost", "127.0.0.1", "[::1]", "testserver", "universalshopping.localhost"]
    if settings.site_base_url:
        from urllib.parse import urlparse
        host = urlparse(settings.site_base_url).hostname
        if host:
            hosts.append(host)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=hosts)
    # A API não é chamada por browsers de terceiros: em produção nenhuma origem; em local só o Streamlit e um frontend local.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[] if prod else ["http://localhost:8501", "http://127.0.0.1:8501", "http://localhost:8502",
                                       "http://127.0.0.1:8502", "http://localhost:3000", "http://127.0.0.1:3000"],
        allow_methods=["*"], allow_headers=["*"],
    )

    @app.get("/health", tags=["sistema"])
    def health() -> dict:
        return {"status": "ok"}

    if settings.api_enabled:
        guard = [Depends(require_api_key)]
        for router in (profile.router, stores.router, search.router, favorites.router, security.router):
            app.include_router(router, dependencies=guard)
    return app


app = create_app()
