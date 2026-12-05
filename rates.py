"""Checkout shipping rates from the Sendcloud shipping method the store buys labels with (SRP: lookup + cache)."""

import time
from typing import Any, Callable, Dict, List, Optional, Protocol, Tuple

CACHE_SECONDS = 600.0


class IShippingMethodSource(Protocol):
    def shipping_methods(self, to_country: str) -> List[Dict[str, Any]]: ...


def _number(value: Any) -> Optional[float]:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


class SendcloudRates:
    """Price of the configured method to a country. The price is per country; the method's weight range gates it."""

    def __init__(self, source: IShippingMethodSource, method_id: int, clock: Callable[[], float] = time.monotonic):
        self._source, self._method_id, self._clock = source, method_id, clock
        self._cache: Dict[str, Tuple[float, Optional[Dict[str, Any]]]] = {}

    def _method(self, country: str) -> Optional[Dict[str, Any]]:
        now = self._clock()
        hit = self._cache.get(country)
        if hit and now - hit[0] < CACHE_SECONDS:
            return hit[1]
        found = next((m for m in self._source.shipping_methods(country) if m.get("id") == self._method_id), None)
        self._cache[country] = (now, found)
        return found

    def rate(self, country: str, weight: float) -> Optional[Dict[str, Any]]:
        """``{"cost", "label"}`` or ``None`` when the method does not serve the country or the parcel weight."""
        method = self._method(country.upper())
        if not method:
            return None
        low, high = _number(method.get("min_weight")), _number(method.get("max_weight"))
        if (low is not None and weight < low) or (high is not None and weight > high):
            return None
        entry = next((c for c in method.get("countries") or [] if str(c.get("iso_2") or "").upper() == country.upper()), None)
        cost = _number((entry or {}).get("price"))
        if cost is None:
            return None
        return {"cost": cost, "label": str(method.get("name") or "")[:80]}
