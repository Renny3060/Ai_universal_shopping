from pathlib import Path
from typing import Optional

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(exist_ok=True)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=BASE_DIR / ".env", extra="ignore")

    # ---------- Base ----------
    database_url: str = f"sqlite:///{(DATA_DIR / 'shopping.db').as_posix()}"
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "llama3.1:8b"
    default_country: str = "PT"
    default_currency: str = "EUR"
    cache_ttl_minutes: int = 60
    max_pages: int = 1   # páginas lidas por loja (só se a loja tiver page_url em stores.py)

    # ---------- APIs oficiais (opcionais): ver official_apis.py e public_apis.py ----------
    ebay_client_id: str = ""
    ebay_client_secret: str = Field("", repr=False)
    bestbuy_api_key: str = Field("", repr=False)
    serpapi_key: str = Field("", repr=False)     # Google Shopping via SerpApi (serpapi.com, plano gratuito)
    serper_key: str = Field("", repr=False)      # Google Shopping via Serper (serper.dev, plano gratuito)
    google_books_api_key: str = Field("", repr=False)
    etsy_api_key: str = Field("", repr=False)
    paid_api_daily_limit: int = 80   # pedidos por dia a cada API com quota (evita gastar o plano gratuito num dia)

    # ---------- Modo de funcionamento ----------
    environment: str = "local"       # "local" (um utilizador, sem login) ou "production" (site público)
    auth_required: bool = False      # True: exige login (OIDC via st.login); cada utilizador só vê os seus dados
    rate_action_per_10min: int = 6    # ações caras da interface por conta (atualizar preços, confirmar stock, verificar loja); 0 = sem limite
    secrets_file: str = ""            # vazio = .streamlit/secrets.toml (credenciais do login; ver DEPLOY.md)
    disabled_stores: str = ""        # lojas a retirar de TODAS as pesquisas (pedido de remoção, litígio): chaves separadas por vírgulas
    allowed_emails: str = ""         # lista separada por vírgulas; vazio = qualquer conta verificada (beta fechado: preencher)
    operator_name: str = ""          # entidade responsável pelo site (páginas legais)
    contact_email: str = ""
    site_base_url: str = ""          # ex.: https://exemplo.pt (ligações para as páginas legais)
    auth_provider: str = ""          # nome do fornecedor em [auth.<nome>] dos segredos do Streamlit; vazio = o fornecedor único em [auth]

    # ---------- Limites de utilização (proteção contra abuso e custos) ----------
    rate_search_per_min: int = 4
    rate_search_per_hour: int = 40
    max_concurrent_searches: int = 2     # pesquisas em simultâneo no servidor (cada uma abre browsers e dezenas de pedidos)
    max_query_chars: int = 4000
    api_rate_per_min: int = 120          # por IP, na API
    search_log_retention_days: int = 90  # histórico de pesquisas: apagado automaticamente depois disto

    # ---------- Cortesia com as lojas ----------
    respect_robots: bool = False         # True (recomendado em produção): não lê páginas que o robots.txt da loja proíbe
    scraper_user_agent: str = ""         # vazio = identidade de browser; preenche para te identificares (ex.: "MeuSite/1.0 (+https://...)")

    # ---------- API ----------
    api_key: str = Field("", repr=False)  # vazio = API aberta (só aceitável em local); obrigatório em produção. repr=False: não aparece em logs
    api_enabled: bool = True
    trust_proxy: bool = False            # True só atrás de um proxy teu (Caddy/Nginx): usa X-Forwarded-For para o IP real

    # ---------- Email (alertas de preço, opcional e só com consentimento) ----------
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = Field("", repr=False)
    smtp_from: str = ""
    smtp_starttls: bool = True

    @field_validator("environment")
    @classmethod
    def _env(cls, v: str) -> str:
        v = v.strip().lower()
        if v not in ("local", "production"):
            raise ValueError("ENVIRONMENT tem de ser 'local' ou 'production'.")
        return v

    @property
    def is_production(self) -> bool:
        return self.environment == "production"

    @property
    def disabled_store_set(self) -> frozenset:
        return frozenset(k.strip().lower() for k in self.disabled_stores.split(",") if k.strip())

    @property
    def allowed_email_set(self) -> frozenset[str]:
        return frozenset(e.strip().lower() for e in self.allowed_emails.split(",") if e.strip())

    def production_problems(self) -> list[str]:
        """O que está mal configurado para um site público. Lista vazia = pronto (ou não é produção)."""
        if not self.is_production:
            return []
        problems: list[str] = []
        if not self.auth_required:
            problems.append("AUTH_REQUIRED=true é obrigatório em produção (sem login, todos partilhariam os mesmos dados).")
        if self.api_enabled and not self.api_key:
            problems.append("API_KEY é obrigatória em produção (ou API_ENABLED=false).")
        if self.database_url.startswith("sqlite") and "memory" in self.database_url:
            problems.append("DATABASE_URL aponta para SQLite em memória: os dados perder-se-iam.")
        if not self.operator_name or not self.contact_email:
            problems.append("OPERATOR_NAME e CONTACT_EMAIL são necessários para as páginas legais (RGPD).")
        if not self.respect_robots:
            problems.append("RESPECT_ROBOTS=true é obrigatório em produção (ler páginas que o robots.txt das lojas proíbe é o maior risco legal do site).")
        if not self.scraper_user_agent:
            problems.append("SCRAPER_USER_AGENT é obrigatório em produção: o site tem de se identificar às lojas (ex.: \"MeuSite/1.0 (+https://exemplo.pt/contacto)\").")
        return problems

    def auth_secret_problems(self) -> list[str]:
        """Em produção com login: o segredo que assina o cookie de sessão tem de ser teu, aleatório e longo. O do exemplo é público
        (está no repositório): quem o conhecer forja a sessão de qualquer email e ignora a lista de convidados."""
        if not (self.is_production and self.auth_required):
            return []
        import tomllib
        path = Path(self.secrets_file) if self.secrets_file else BASE_DIR / ".streamlit" / "secrets.toml"
        try:
            auth = tomllib.loads(path.read_text(encoding="utf-8")).get("auth", {})
        except (OSError, ValueError):
            return [f"{path.name} em falta ou inválido: o login não funciona (ver DEPLOY.md, secção 4)."]
        problems: list[str] = []
        cookie = str(auth.get("cookie_secret", ""))
        if len(cookie) < 32 or "SUBSTITUI" in cookie.upper():
            problems.append("cookie_secret em falta, de exemplo ou curto: gera um com 32+ caracteres aleatórios "
                            "(python -c \"import secrets;print(secrets.token_urlsafe(48))\").")
        creds = " ".join(str(auth.get(k, "")) for k in ("client_id", "client_secret", "redirect_uri"))
        if not auth.get("client_id") or not auth.get("client_secret") or "SUBSTITUI" in creds.upper():
            problems.append("client_id/client_secret do login por preencher no secrets.toml.")
        if not str(auth.get("redirect_uri", "")).startswith("https://"):
            problems.append("redirect_uri tem de ser https:// em produção.")
        return problems

    def production_warnings(self) -> list[str]:
        """Recomendações que não impedem o arranque mas devem ser vistas antes de abrir o site ao público."""
        if not self.is_production:
            return []
        warnings: list[str] = []
        if not self.allowed_email_set:
            warnings.append("ALLOWED_EMAILS vazio: qualquer conta com email verificado pode entrar (aceitável só depois de rever o risco legal).")
        if not self.site_base_url:
            warnings.append("SITE_BASE_URL vazio: as ligações para as páginas legais não aparecem na app.")
        return warnings


settings = Settings()
