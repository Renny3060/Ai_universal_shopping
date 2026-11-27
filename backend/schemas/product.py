from typing import Optional

from pydantic import BaseModel, Field


class ProductResult(BaseModel):
    """Um artigo encontrado numa loja (saída dos agentes do Grupo 2)."""
    store: str
    external_id: str
    title: str
    url: str
    price: float = Field(allow_inf_nan=False)      # NaN/inf quebram a ordenação, o JSON e os totais
    currency: str = "EUR"
    image_url: Optional[str] = None
    shipping: Optional[float] = Field(default=None, allow_inf_nan=False)
    seller_name: Optional[str] = None
    seller_rating: Optional[float] = None
    origin_country: Optional[str] = None
    condition: str = "new"
    in_stock: bool = True
    original_price: Optional[float] = Field(default=None, allow_inf_nan=False)     # preço na moeda da loja, se foi convertido para EUR
    original_currency: Optional[str] = None
    delivery_days: Optional[int] = None      # prazo indicado pela loja, se houver
    warranty_months: Optional[int] = None   # garantia indicada pela loja, se houver