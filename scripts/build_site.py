"""Constrói o site público (início + páginas legais) em site/dist, a partir dos modelos em site/src.

Uso:
  python -m scripts.build_site            # produção: exige todos os dados; recusa gerar se faltar algum
  python -m scripts.build_site --draft    # pré-visualização local: marcas em falta ficam visíveis como [PREENCHER: ...]

Dados (variáveis de ambiente ou .env): SITE_BASE_URL, OPERATOR_NAME, CONTACT_EMAIL, HOSTING_PROVIDER (obrigatórios);
SEARCH_LOG_RETENTION_DAYS, AFFILIATE_NOTE (opcionais). LEGAL_REVIEWED=true retira o aviso de rascunho das páginas legais:
só o ponhas depois de um jurista rever os textos (são modelos, não aconselhamento jurídico)."""
import html
import os
import re
import shutil
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Optional

from backend.config import BASE_DIR, settings

SRC = BASE_DIR / "site" / "src"
DIST = BASE_DIR / "site" / "dist"
FONTS = BASE_DIR / "frontend" / "static" / "fonts"
REQUIRED = ("SITE_BASE_URL", "OPERATOR_NAME", "CONTACT_EMAIL", "HOSTING_PROVIDER")
PAGES = ("index.html", "privacidade.html", "termos.html", "cookies.html")
PLACEHOLDER = re.compile(r"\{\{([A-Z_]+)\}\}")

DRAFT_HTML = ('<p class="draft" role="note"><strong>Rascunho:</strong> este texto é um modelo ainda não revisto por um jurista. '
              "Não o publiques como definitivo.</p>")


def _env(name: str, fallback: str = "") -> str:
    return (os.environ.get(name) or fallback or "").strip()


def collect_values(env_get=_env) -> dict[str, str]:
    """Valores das marcas, a partir do ambiente e das definições da app."""
    return {
        "SITE_BASE_URL": env_get("SITE_BASE_URL", settings.site_base_url).rstrip("/"),
        "OPERATOR_NAME": env_get("OPERATOR_NAME", settings.operator_name),
        "CONTACT_EMAIL": env_get("CONTACT_EMAIL", settings.contact_email),
        "HOSTING_PROVIDER": env_get("HOSTING_PROVIDER"),
        "RETENTION_DAYS": env_get("SEARCH_LOG_RETENTION_DAYS", str(settings.search_log_retention_days)),
        "AFFILIATE_NOTE": env_get("AFFILIATE_NOTE"),
        "LEGAL_REVIEWED": env_get("LEGAL_REVIEWED").lower(),
    }


def validate(values: dict[str, str], draft: bool) -> list[str]:
    """Problemas que impedem uma publicação a sério. Em --draft não há impedimentos."""
    if draft:
        return []
    problems = [f"{k} em falta" for k in REQUIRED if not values.get(k)]
    base = values.get("SITE_BASE_URL", "")
    if base and not base.startswith("https://"):
        problems.append("SITE_BASE_URL tem de começar por https://")
    email = values.get("CONTACT_EMAIL", "")
    if email and not re.fullmatch(r"[^@\s<>\"']+@[^@\s<>\"']+\.[^@\s<>\"']+", email):
        problems.append("CONTACT_EMAIL não parece um email válido")
    return problems


def render(template: str, values: dict[str, str], draft: bool, today: Optional[date] = None) -> str:
    """Substitui {{MARCA}} por valores com HTML escapado. Levanta ValueError se ficar alguma marca por resolver."""
    today = today or date.today()
    reviewed = values.get("LEGAL_REVIEWED") in ("1", "true", "yes", "sim")
    subs: dict[str, str] = {}
    for key in ("SITE_BASE_URL", "OPERATOR_NAME", "CONTACT_EMAIL", "HOSTING_PROVIDER", "RETENTION_DAYS", "AFFILIATE_NOTE"):
        value = values.get(key, "")
        if not value and draft and key in REQUIRED:
            value = f"[PREENCHER: {key}]"
        subs[key] = html.escape(value, quote=True)
    subs["LAST_UPDATED"] = today.strftime("%d/%m/%Y")
    subs["DRAFT_NOTICE"] = "" if reviewed and not draft else DRAFT_HTML          # só marcado como revisto depois de revisto

    def swap(m: "re.Match[str]") -> str:
        key = m.group(1)
        if key not in subs:
            raise ValueError(f"Marca desconhecida no modelo: {{{{{key}}}}}")
        return subs[key]
    return PLACEHOLDER.sub(swap, template)


def robots_txt(base: str) -> str:
    # A app (/app/) não se indexa: o conteúdo depende do utilizador. Só o início e as páginas legais.
    return f"User-agent: *\nAllow: /\nDisallow: /app/\n\nSitemap: {base}/sitemap.xml\n"


def sitemap_xml(base: str, today: date) -> str:
    urls = "".join(
        f"  <url><loc>{html.escape(base + path)}</loc><lastmod>{today.isoformat()}</lastmod></url>\n"
        for path in ("/", "/privacidade.html", "/termos.html", "/cookies.html")
    )
    return f'<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n{urls}</urlset>\n'


def security_txt(base: str, contact: str, today: date) -> str:
    return (f"Contact: mailto:{contact}\nExpires: {(today + timedelta(days=365)).isoformat()}T00:00:00.000Z\n"
            f"Preferred-Languages: pt, en\nCanonical: {base}/.well-known/security.txt\n")


def build(values: dict[str, str], draft: bool = False, src: Path = SRC, dist: Path = DIST,
          fonts: Path = FONTS, today: Optional[date] = None) -> list[Path]:
    problems = validate(values, draft)
    if problems:
        raise ValueError("Não se gera o site público: " + "; ".join(problems) + ".")
    today = today or date.today()
    if dist.exists():
        shutil.rmtree(dist)
    (dist / "assets" / "fonts").mkdir(parents=True)
    written: list[Path] = []
    for name in (*PAGES, "404.html"):
        out = dist / name
        out.write_text(render((src / name).read_text(encoding="utf-8"), values, draft, today), encoding="utf-8")
        written.append(out)
    shutil.copy2(src / "assets" / "site.css", dist / "assets" / "site.css")
    for logo in ("logo-mark.svg", "logo.svg", "logo-192.png", "universal-shopping.ico"):   # identidade visual (scripts/make_logo.py)
        if (src / "assets" / logo).exists():
            shutil.copy2(src / "assets" / logo, dist / "assets" / logo)
    if fonts.exists():
        for f in fonts.glob("*.woff2"):
            shutil.copy2(f, dist / "assets" / "fonts" / f.name)
    base = values.get("SITE_BASE_URL") or "https://exemplo.pt"
    contact = values.get("CONTACT_EMAIL") or "seguranca@exemplo.pt"
    (dist / "robots.txt").write_text(robots_txt(base), encoding="utf-8")
    (dist / "sitemap.xml").write_text(sitemap_xml(base, today), encoding="utf-8")
    (dist / ".well-known").mkdir()
    (dist / ".well-known" / "security.txt").write_text(security_txt(base, contact, today), encoding="utf-8")
    return written


def main() -> int:
    draft = "--draft" in sys.argv
    try:
        files = build(collect_values(), draft=draft)
    except ValueError as e:
        print(f"ERRO: {e}", file=sys.stderr)
        print("Define as variáveis em falta (ver o início deste ficheiro) ou usa --draft só para pré-visualizar.", file=sys.stderr)
        return 1
    print(f"Site gerado em {DIST} ({len(files)} páginas){' [RASCUNHO]' if draft else ''}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
