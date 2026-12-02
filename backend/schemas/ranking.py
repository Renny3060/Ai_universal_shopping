from typing import Optional

from pydantic import BaseModel, Field

from backend.schemas.product import ProductResult


class RankedProduct(BaseModel):
    product: ProductResult
    shipping: Optional[float] = None      # None = desconhecido
    taxes: float = 0.0
    total_cost: float
    category: Optional[str] = None
    score: float = 0.0
    warnings: list[str] = Field(default_factory=list)
    # Preenchidos pelo passo de enriquecimento (Grupo 3). None = não calculado/desconhecido.
    warranty_months: Optional[int] = None
    warranty_estimated: bool = False
    delivery_days: Optional[int] = None
    delivery_estimated: bool = False
    ships_from: Optional[str] = None
    store_region: Optional[str] = None
    vendor_risk: Optional[str] = None
    vendor_note: Optional[str] = None
    stock_confirmed: bool = False         # a página do produto confirmou que há stock (botão «Confirmar stock e portes»)


class RejectedProduct(BaseModel):
    product: ProductResult
    reason: str