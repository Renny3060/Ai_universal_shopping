"""Impostos de importação a somar ao preço de uma loja fora da UE.

Regras (confirmadas em 2026-12-02 nas páginas da Comissão Europeia, taxation-customs.ec.europa.eu):
- Desde 2021 todas as importações pagam IVA, à taxa do país de destino. Até 150 € é cobrado no checkout (IOSS)
  ou pela transportadora; acima de 150 € é cobrado na alfândega.
- De 1 jul 2026 a 1 jul 2028 há um direito fixo de 3 € por artigo em encomendas até 150 € vindas de fora da UE
  (Regulamento (UE) 2026/382). Acima de 150 € aplicam-se os direitos normais do produto (`duty_rate` da loja).
O IVA usa a taxa normal do país; taxas reduzidas (ex.: livros) não são consideradas."""
from datetime import date
from typing import Optional

from backend.services.regions import in_eu

VAT_PT = 0.23              # IVA continental (taxa por defeito)
CUSTOMS_THRESHOLD = 150.0  # limite de valor da encomenda para o regime simplificado
LOW_VALUE_FLAT_DUTY = 3.0  # EUR por artigo, encomendas até 150 € de fora da UE
FLAT_DUTY_FROM = date(2026, 7, 1)
FLAT_DUTY_UNTIL = date(2028, 7, 1)     # até ao Centro de Dados Aduaneiros; depois aplicam-se os direitos normais

# Taxa normal de IVA por país da UE (2026).
VAT_RATES = {
    "AT": 0.20, "BE": 0.21, "BG": 0.20, "HR": 0.25, "CY": 0.19, "CZ": 0.21, "DK": 0.25, "EE": 0.24,
    "FI": 0.255, "FR": 0.20, "DE": 0.19, "GR": 0.24, "HU": 0.27, "IE": 0.23, "IT": 0.22, "LV": 0.21,
    "LT": 0.21, "LU": 0.17, "MT": 0.18, "NL": 0.21, "PL": 0.23, "PT": 0.23, "RO": 0.21, "SK": 0.23,
    "SI": 0.22, "ES": 0.21, "SE": 0.25,
}


def vat_rate(country: Optional[str]) -> float:
    return VAT_RATES.get((country or "PT").strip().upper(), VAT_PT)


def flat_duty_today(today: Optional[date] = None) -> float:
    """Direito fixo por artigo em vigor na data (0 fora do período 1 jul 2026 - 1 jul 2028)."""
    day = today or date.today()
    return LOW_VALUE_FLAT_DUTY if FLAT_DUTY_FROM <= day < FLAT_DUTY_UNTIL else 0.0


def calc_taxes(
    price: float,
    shipping: float = 0.0,
    region: str = "PT",
    duty_rate: float = 0.0,
    low_value_flat_duty: Optional[float] = None,
    dest_country: str = "PT",
    vat_included: bool = False,
    today: Optional[date] = None,
) -> tuple[float, list[str]]:
    """Impostos a somar ao preço. Devolve (valor, notas).

    region: 'PT' ou 'EU' (preço já inclui IVA -> 0) | 'NON_EU' (loja fora da UE).
    duty_rate: taxa de direitos aduaneiros do tipo de produto, para encomendas acima de 150 € (por defeito 0).
    low_value_flat_duty: direito fixo por artigo até 150 €; None = o valor da UE em vigor (3 €).
    dest_country: país de entrega (define a taxa de IVA). Fora da UE não se calcula nada.
    vat_included: o preço de listagem já traz IVA (lojas IOSS, ex.: AliExpress); só vale até 150 €.
    """
    notes: list[str] = []
    if region != "NON_EU":
        return 0.0, notes
    if not in_eu(dest_country):
        notes.append("Loja fora da UE: impostos de importação do teu país não calculados.")
        return 0.0, notes

    rate = vat_rate(dest_country)
    if price <= CUSTOMS_THRESHOLD:
        duty = flat_duty_today(today) if low_value_flat_duty is None else low_value_flat_duty
        if vat_included:
            vat = 0.0
            notes.append("Loja fora da UE: o preço já inclui IVA (IOSS); somado o direito fixo de "
                         f"{duty:.0f} € por artigo, se aplicável.")
        else:
            vat = (price + shipping + duty) * rate
            notes.append("Loja fora da UE: IVA cobrado no checkout (se a loja estiver no IOSS) ou pela transportadora"
                         + (f"; inclui o direito fixo de {duty:.0f} € por artigo." if duty else "."))
    else:
        duty = (price + shipping) * duty_rate
        vat = (price + shipping + duty) * rate
        notes.append(
            "Acima de 150 EUR: IVA e direitos cobrados na alfândega; a transportadora "
            "pode cobrar taxa de desalfandegamento (não incluída)."
        )
    return round(vat + duty, 2), notes
