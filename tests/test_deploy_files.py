"""O que dá para verificar da implantação SEM Docker: as propriedades de segurança dos ficheiros. A construção da imagem e o
arranque do Chromium dentro do contentor são verificados pelo CI (.github/workflows/ci.yml)."""
import re
from pathlib import Path

import pytest
import yaml

from backend.config import Settings

ROOT = Path(__file__).resolve().parent.parent
read = lambda p: (ROOT / p).read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def compose():
    return yaml.safe_load(read("docker-compose.yml"))


# ---------- docker-compose ----------
def test_so_o_caddy_publica_portas(compose):
    services = compose["services"]
    assert set(services) == {"app", "alerts", "backup", "caddy"}
    for name, svc in services.items():
        if name == "caddy":
            assert set(svc["ports"]) == {"80:80", "443:443", "443:443/udp"}
        else:
            assert "ports" not in svc, f"{name} não pode publicar portas"            # a app nunca fica exposta diretamente
    assert services["app"]["expose"] == ["8501"]


def test_servicos_da_app_correm_com_privilegios_minimos(compose):
    for name in ("app", "alerts", "backup"):
        svc = compose["services"][name]
        assert svc["cap_drop"] == ["ALL"] and "no-new-privileges:true" in svc["security_opt"], name
        assert svc.get("mem_limit"), f"{name} sem limite de memória"
        assert svc["env_file"] == ".env.production" and not svc.get("privileged") and svc.get("network_mode") != "host"
        assert not any(str(v).startswith(("/:", "/etc", "/var/run/docker.sock")) for v in svc.get("volumes", []))


def test_producao_nao_pode_ser_desligada_por_engano(compose):
    env = compose["services"]["app"]["environment"]
    assert env["ENVIRONMENT"] == "production" and env["AUTH_REQUIRED"] == "true"           # fixos: o env_file não os pode mudar


def test_healthchecks_e_dependencias(compose):
    app = compose["services"]["app"]
    assert "/app/_stcore/health" in " ".join(app["healthcheck"]["test"]) and app["shm_size"]          # Chromium precisa de /dev/shm
    for name in ("alerts", "backup"):
        assert compose["services"][name]["healthcheck"] == {"disable": True}
        assert compose["services"][name]["depends_on"]["app"]["condition"] == "service_healthy"
    assert compose["services"]["caddy"]["depends_on"]["app"]["condition"] == "service_healthy"


def test_volumes_declarados_e_usados(compose):
    declared = set(compose["volumes"])
    used = {v.split(":")[0] for s in compose["services"].values() for v in s.get("volumes", []) if not v.startswith(("./", "/"))}
    assert used <= declared and {"appdata", "sitedist", "caddy_data"} <= declared
    caddy_vols = " ".join(compose["services"]["caddy"]["volumes"])
    assert "sitedist:/srv/site:ro" in caddy_vols and "Caddyfile:/etc/caddy/Caddyfile:ro" in caddy_vols     # só leitura
    assert "secrets.toml:/app/.streamlit/secrets.toml:ro" in " ".join(compose["services"]["app"]["volumes"])


def test_imagens_com_versao_fixa(compose):
    assert compose["services"]["caddy"]["image"].split(":")[1] not in ("latest", "")
    assert "latest" not in read("Dockerfile").split("FROM", 1)[1].splitlines()[0]


def test_domain_e_obrigatorio_e_o_compose_explica_o_env_file():
    text = read("docker-compose.yml")
    assert "${DOMAIN:?" in text and "--env-file .env.production" in text


def test_sem_segredos_nos_ficheiros_de_implantacao():
    secret = re.compile(r"(?i)(password|secret|api_key|token)\s*[:=]\s*['\"]?[A-Za-z0-9+/_\-]{20,}")
    for f in ("docker-compose.yml", "Caddyfile", "Dockerfile", ".env.production.example", ".streamlit/secrets.toml.example"):
        text = "\n".join(l for l in read(f).splitlines() if "SUBSTITUI" not in l)       # marcadores de exemplo não são segredos
        assert not secret.search(text), f


# ---------- Dockerfile e entrypoint ----------
def test_dockerfile_nao_corre_como_root_e_tem_healthcheck():
    d = read("Dockerfile")
    assert d.index("USER app") > d.index("useradd") and d.rstrip().splitlines()[-1].startswith("ENTRYPOINT")
    assert "HEALTHCHECK" in d and "/app/_stcore/health" in d and "CHROMIUM_NO_SANDBOX=1" in d
    assert not re.search(r"(?m)^COPY\s+.*\.env", d) and "pip install -r requirements.txt" in d
    assert d.index("COPY requirements.txt") < d.index("COPY --chown=app:app . .")           # dependências em cache antes do código


def test_entrypoint_gera_o_site_antes_de_arrancar_e_falha_cedo():
    sh = read("scripts/docker_entrypoint.sh")
    assert sh.startswith("#!/bin/sh") and "set -e" in sh and "\r" not in sh
    assert sh.index("scripts.build_site") < sh.index("exec streamlit")
    assert "--server.baseUrlPath app" in sh and "--server.enableXsrfProtection true" in sh and "--server.address 0.0.0.0" in sh


def test_dockerignore_exclui_segredos_dados_e_testes():
    ig = read(".dockerignore").splitlines()
    for must in (".env", ".env.*", "secrets.toml", "data/*", "*.db", ".git", "venv", "tests"):
        assert must in ig, must
    assert "!.env.production.example" in ig and "!data/stores_auto.json" in ig


def test_gitignore_protege_os_segredos_de_producao():
    gi = read(".gitignore").splitlines()
    for must in (".env", ".env.production", "secrets.toml", "site/dist/", "data/backups/", "*.db"):
        assert must in gi or any(l.strip() == must for l in gi), must


def test_fins_de_linha_unix_nos_ficheiros_de_contentor():
    ga = read(".gitattributes")
    for f in ("*.sh", "Dockerfile", "docker-compose.yml", "Caddyfile"):
        assert f"{f} text eol=lf" in ga
    for f in ("scripts/docker_entrypoint.sh", "Dockerfile", "docker-compose.yml", "Caddyfile"):
        assert b"\r" not in (ROOT / f).read_bytes(), f


# ---------- Caddyfile ----------
def test_caddy_cabecalhos_https_e_proxy():
    c = read("Caddyfile")
    for piece in ("{$DOMAIN}", "Strict-Transport-Security", "X-Content-Type-Options", "Referrer-Policy", "Permissions-Policy", "-Server",
                  "reverse_proxy app:8501", "@interno path /app/_stcore/metrics", "handle @interno", "handle /app*", "root * /srv/site", "file_server", "handle_errors", "rewrite * /404.html"):
        assert piece in c, piece
    assert "Content-Security-Policy" in c and "default-src 'self'" in c and "frame-ancestors 'none'" in c      # CSP para as páginas estáticas
    assert "Access-Control-Allow-Origin" not in c and "tls internal" not in c and "http://" not in c.replace("http://localhost", "")


# ---------- .env.production.example ----------
KNOWN_EXTRAS = {"DOMAIN", "HOSTING_PROVIDER", "LEGAL_REVIEWED", "AFFILIATE_NOTE", "SEARCH_LOG_RETENTION_DAYS"}


def _example_keys():
    keys = set()
    for line in read(".env.production.example").splitlines():
        m = re.match(r"^\s*#?\s*([A-Z][A-Z0-9_]+)=", line)
        if m:
            keys.add(m.group(1))
    return keys


def test_todas_as_variaveis_do_exemplo_existem_na_configuracao():
    """Apanha gralhas e variáveis esquecidas: uma chave mal escrita seria ignorada em silêncio e a funcionalidade ficaria desligada."""
    fields = {f.upper() for f in Settings.model_fields}
    unknown = _example_keys() - fields - KNOWN_EXTRAS
    assert not unknown, f"variáveis sem efeito: {sorted(unknown)}"


def test_o_exemplo_cobre_o_que_a_producao_exige():
    keys = _example_keys()
    for needed in ("DOMAIN", "SITE_BASE_URL", "OPERATOR_NAME", "CONTACT_EMAIL", "HOSTING_PROVIDER", "RESPECT_ROBOTS", "API_ENABLED", "ALLOWED_EMAILS",
                   "RATE_SEARCH_PER_MIN", "MAX_CONCURRENT_SEARCHES", "PAID_API_DAILY_LIMIT", "SEARCH_LOG_RETENTION_DAYS", "SMTP_HOST", "LEGAL_REVIEWED"):
        assert needed in keys, needed


def test_valores_por_defeito_do_exemplo_sao_os_seguros():
    text = read(".env.production.example")
    assert "LEGAL_REVIEWED=false" in text and "RESPECT_ROBOTS=true" in text and "API_ENABLED=false" in text


def test_exemplo_de_producao_com_valores_reais_passa_a_validacao(monkeypatch):
    """Preencher só o essencial do exemplo tem de dar uma configuração aceite pela app."""
    env = {}
    for line in read(".env.production.example").splitlines():
        m = re.match(r"^([A-Z][A-Z0-9_]+)=(.*)$", line)
        if m:
            env[m.group(1)] = m.group(2).strip()
    env.update(ENVIRONMENT="production", AUTH_REQUIRED="true", ALLOWED_EMAILS="a@b.pt", SCRAPER_USER_AGENT="Meu/1.0")
    for k in list(env):
        if k not in {f.upper() for f in Settings.model_fields}:
            env.pop(k)
    s = Settings(_env_file=None, **{k.lower(): v for k, v in env.items() if v != ""})
    assert s.production_problems() == [] and s.production_warnings() == []


def test_secrets_exemplo_tem_o_que_o_streamlit_exige():
    import tomllib
    t = tomllib.loads(read(".streamlit/secrets.toml.example"))["auth"]
    assert {"redirect_uri", "cookie_secret", "client_id", "client_secret", "server_metadata_url"} <= set(t)
    assert t["redirect_uri"].endswith("/app/oauth2callback")                              # coerente com server.baseUrlPath=app


# ---------- CI ----------
def test_ci_corre_testes_e_valida_a_imagem():
    ci = yaml.safe_load(read(".github/workflows/ci.yml"))
    assert ci["permissions"] == {"contents": "read"}                                      # mínimo necessário
    jobs = ci["jobs"]
    assert set(jobs) == {"testes", "imagem"} and jobs["imagem"]["needs"] == "testes"
    steps = " ".join(str(s) for j in jobs.values() for s in j["steps"])
    for piece in ("pytest", "docker build", "chromium ok", "compose --env-file .env.production config"):
        assert piece in steps, piece
    assert all(re.search(r"@v\d+$", s["uses"]) for j in jobs.values() for s in j["steps"] if "uses" in s)   # ações com versão


def test_requisitos_tem_o_necessario_para_producao():
    r = read("requirements.txt").lower()
    for pkg in ("authlib", "streamlit", "httpx", "fastapi", "pyyaml"):
        assert pkg in r, pkg


def test_streamlit_sem_vigilante_de_ficheiros_para_aguentar_varias_sessoes():
    """O vigilante percorre todos os módulos a cada execução, no fio principal: com 10 sessões o carregamento passava de 6 s para 57 s."""
    cfg = read(".streamlit/config.toml")
    assert 'fileWatcherType = "none"' in cfg and "runOnSave = false" in cfg
