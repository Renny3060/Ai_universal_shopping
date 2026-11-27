import math
import re
from typing import Optional


def parse_price(text: str) -> Optional[float]:
    """'1 299,99 €' -> 1299.99 | '1.299,00€' -> 1299.0 | '€1,299.50' -> 1299.5"""
    if not text:
        return None
    m = re.search(r"\d[\d\s\u00a0.,]*", text)
    if not m:
        return None
    s = re.sub(r"\s+", "", m.group(0))   # \s apanha espa\u00e7o, nbsp e o espa\u00e7o fino \u202f (FR/ES)
    s = s.rstrip(".,")

    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):          # 1.299,99
            s = s.replace(".", "").replace(",", ".")
        else:                                     # 1,299.99
            s = s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".") if len(s.split(",")[-1]) in (1, 2) else s.replace(",", "")
    elif "." in s:
        parts = s.split(".")
        if len(parts) > 1 and len(parts[-1]) == 3:  # 1.299 -> milhares
            s = s.replace(".", "")
    try:
        value = float(s)
    except ValueError:
        return None
    return value if math.isfinite(value) else None   # "9"*400 daria inf