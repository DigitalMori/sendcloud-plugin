"""Sendcloud service points as the core's neutral pickup points (SRP: mapping only, the client does the I/O)."""

from typing import Any, Dict, List, Optional, Protocol

PROVIDER_ID = "sendcloud"


class IServicePointSource(Protocol):
    def service_points(self, country: str, postal_code: str, carrier: str = "", limit: int = 20) -> List[Dict[str, Any]]: ...


def to_pickup_point(raw: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """One Sendcloud service point; closed or id-less points are skipped."""
    if raw.get("id") in (None, "") or raw.get("is_active") is False:
        return None
    street = " ".join(f"{raw.get('street') or ''} {raw.get('house_number') or ''}".split())
    return {
        "id": str(raw["id"]),
        "carrier": str(raw.get("carrier") or ""),
        "name": str(raw.get("name") or ""),
        "address": street,
        "city": str(raw.get("city") or ""),
        "postal_code": str(raw.get("postal_code") or ""),
        "distance_m": raw.get("distance"),
    }


def pickup_points_near(source: IServicePointSource, country: str, postal_code: str) -> List[Dict[str, Any]]:
    return [point for point in map(to_pickup_point, source.service_points(country, postal_code)) if point]


def service_point_id(order: Any) -> Optional[int]:
    """The Sendcloud service point the customer chose for ``order`` (a customer-facing order DTO), if any."""
    point = getattr(order, "pickup_point", None)
    if not isinstance(point, dict) or point.get("provider") != PROVIDER_ID:
        return None
    try:
        return int(point["id"])
    except (KeyError, TypeError, ValueError):
        return None
