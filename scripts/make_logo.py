"""Gera a identidade visual do Universal Shopping: o "U" com o ponto da marca ("Universal.Shopping").

    python -m scripts.make_logo

Escreve em frontend/static/brand/ (usado pela app e pelo atalho do Windows) e site/src/assets/ (site público):
logo-mark.svg, logo.svg (com o nome), PNGs (32 a 512 px) e universal-shopping.ico (16 a 256 px).
É o único sítio onde o desenho está definido: para mudar o logótipo, altera MARK e corre outra vez."""
import shutil
from pathlib import Path

NAVY, BLUE, BLUE_LIGHT, WHITE = "#16201B", "#1E6B4F", "#FFD43B", "#FFFFFF"   # tinta, verde-garrafa, amarelo da etiqueta

ROOT = Path(__file__).resolve().parent.parent
BRAND = ROOT / "frontend" / "static" / "brand"
SITE_ASSETS = ROOT / "site" / "src" / "assets"

# Desenho numa grelha 100x100: quadrado arredondado, um "U" grosso e o ponto da marca no topo da haste direita.
MARK = (f'<rect width="100" height="100" rx="22" fill="{NAVY}"/>'
        f'<path d="M30 25V54a20 20 0 0 0 40 0V43" fill="none" stroke="{WHITE}" stroke-width="12" stroke-linecap="round"/>'
        f'<circle cx="70" cy="26" r="8" fill="{BLUE_LIGHT}"/>')


def mark_svg(size: int | None = None) -> str:
    dim = f' width="{size}" height="{size}"' if size else ""
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100"{dim} role="img" aria-label="Universal Shopping">{MARK}</svg>'


def logo_svg() -> str:
    """Marca + nome. O texto usa a fonte da app com alternativas de sistema, por isso serve em páginas, não como ficheiro de impressão."""
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 420 100" role="img" aria-label="Universal Shopping">'
            f'<g>{MARK}</g>'
            f'<text x="118" y="66" font-family="Bricolage Grotesque, Segoe UI, Arial, sans-serif" font-size="46" font-weight="700" '
            f'fill="{NAVY}" letter-spacing="-1">Universal<tspan fill="{BLUE}">.</tspan>Shopping</text></svg>')


def render_pngs(svg: str, sizes: list[int]) -> dict[int, bytes]:
    from playwright.sync_api import sync_playwright
    out: dict[int, bytes] = {}
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for size in sizes:
            page = browser.new_page(viewport={"width": size, "height": size})
            page.set_content(f'<body style="margin:0;background:transparent">{svg.replace("<svg ", f"<svg width=%d height=%d " % (size, size), 1)}</body>')
            out[size] = page.screenshot(omit_background=True, clip={"x": 0, "y": 0, "width": size, "height": size})
            page.close()
        browser.close()
    return out


def build() -> list[Path]:
    from io import BytesIO
    from PIL import Image
    BRAND.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []

    def write(path: Path, data: str | bytes) -> None:
        path.write_bytes(data.encode("utf-8") if isinstance(data, str) else data)
        written.append(path)

    write(BRAND / "logo-mark.svg", mark_svg())
    write(BRAND / "logo.svg", logo_svg())
    pngs = render_pngs(mark_svg(), [32, 64, 192, 256, 512])
    for size, data in pngs.items():
        write(BRAND / f"logo-{size}.png", data)
    big = Image.open(BytesIO(pngs[256])).convert("RGBA")
    ico = BRAND / "universal-shopping.ico"
    big.save(ico, format="ICO", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    written.append(ico)

    SITE_ASSETS.mkdir(parents=True, exist_ok=True)           # site público: favicon e logótipo
    for name in ("logo-mark.svg", "logo.svg", "universal-shopping.ico", "logo-192.png"):
        shutil.copy2(BRAND / name, SITE_ASSETS / name)
        written.append(SITE_ASSETS / name)
    return written


if __name__ == "__main__":
    for f in build():
        print("escrito:", f.relative_to(ROOT))
