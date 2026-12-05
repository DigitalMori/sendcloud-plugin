"""Buying labels and keeping parcels in step with Sendcloud (orders are reached only through ports)."""

import logging
from typing import Any, Callable, Dict, Optional, Protocol

from app.plugins.sendcloud.address import split_address
from app.plugins.sendcloud.client import SendcloudAPIError, SendcloudClient
from app.plugins.sendcloud.config import SendcloudConfig
from app.plugins.sendcloud.errors import SendcloudNotConfiguredError, SendcloudParcelError, SendcloudParcelNotFoundError
from app.plugins.sendcloud.models import SendcloudParcelORM
from app.plugins.sendcloud.pickup_points import service_point_id
from app.plugins.sendcloud.repository import SendcloudParcelRepository

logger = logging.getLogger(__name__)

MIN_WEIGHT_KG = 0.001
DELIVERED_STATUS_ID = 11  # Sendcloud: "Delivered"


class IOrderStatusChanger(Protocol):
    def update_status(self, order_id: int, new_status: str, current_user: Optional[Any] = None) -> Any: ...


def parcel_payload(order: Any, config: SendcloudConfig) -> Dict[str, Any]:
    """The Sendcloud ``parcel`` object for ``order`` (a customer-facing order DTO)."""
    street, number = split_address(getattr(order, "shipping_address", "") or "")
    weight = max(float(getattr(order, "total_weight", 0) or 0), MIN_WEIGHT_KG)
    payload: Dict[str, Any] = {
        "name": getattr(order, "shipping_name", None) or "",
        "address": street,
        "house_number": number,
        "city": getattr(order, "shipping_city", None) or "",
        "postal_code": getattr(order, "shipping_postal_code", None) or "",
        "country": (getattr(order, "shipping_country", None) or "").upper(),
        "telephone": getattr(order, "shipping_phone", None) or "",
        "email": getattr(order, "shipping_email", None) or "",
        "order_number": order.order_number,
        "weight": f"{weight:.3f}",
        "request_label": True,
        "shipment": {"id": config.shipping_method_id},
    }
    service_point = service_point_id(order)
    if service_point:
        payload["to_service_point"] = service_point
    if config.sender_address_id:
        payload["sender_address"] = config.sender_address_id
    return payload


def _missing_fields(payload: Dict[str, Any]) -> list:
    required = ("name", "address", "city", "postal_code", "country")
    return [field for field in required if not payload.get(field)]


def _label_url(parcel: Dict[str, Any]) -> Optional[str]:
    label = parcel.get("label") or {}
    normal = label.get("normal_printer") or []
    return label.get("label_printer") or (normal[0] if normal else None)


class ParcelService:
    def __init__(
        self,
        client: SendcloudClient,
        config: SendcloudConfig,
        parcels: SendcloudParcelRepository,
        order_reader: Callable[[int], Any],
        orders: Optional[IOrderStatusChanger] = None,
    ):
        self._client = client
        self._config = config
        self._parcels = parcels
        self._order_reader = order_reader
        self._orders = orders

    def parcel_of(self, order_id: int) -> Optional[SendcloudParcelORM]:
        return self._parcels.for_order(order_id)

    def create_label(self, order_id: int, current_user: Optional[Any] = None, mark_shipped: bool = True) -> SendcloudParcelORM:
        """Idempotent: an order that already has a parcel gets that parcel back."""
        if not self._config.can_buy_labels:
            raise SendcloudNotConfiguredError("Set the Sendcloud keys and the shipping method id in the plugin settings.")
        existing = self._parcels.for_order(order_id)
        if existing is not None:
            return existing
        order = self._order_reader(order_id)
        if getattr(order, "delivery_method", "shipping") != "shipping":
            raise SendcloudParcelError("Only orders shipped by courier can get a label.")
        payload = parcel_payload(order, self._config)
        missing = _missing_fields(payload)
        if missing:
            raise SendcloudParcelError("The order is missing: " + ", ".join(missing) + ".")
        try:
            data = self._client.create_parcel(payload)
        except SendcloudAPIError as exc:
            raise SendcloudParcelError(str(exc)) from exc
        if not data.get("id"):
            raise SendcloudParcelError("Invalid response from Sendcloud.")
        parcel = self._parcels.add(SendcloudParcelORM(order_id=order_id, parcel_id=int(data["id"])))
        self._apply(parcel, data)
        self._parcels.commit()
        if mark_shipped and self._orders is not None:
            self._mark_shipped(order, current_user)
        return parcel

    def _mark_shipped(self, order: Any, current_user: Optional[Any]) -> None:
        if getattr(order, "status", None) in ("pending", "processing"):
            try:
                self._orders.update_status(order.id, "shipped", current_user)
            except Exception:  # the label is bought and stored: a status refusal must not hide it
                logger.warning("Order %s could not be marked as shipped after its label was created.", order.id, exc_info=True)

    def label_pdf(self, order_id: int) -> bytes:
        parcel = self._parcels.for_order(order_id)
        if parcel is None or not parcel.label_url:
            raise SendcloudParcelNotFoundError("No label for this order.")
        try:
            return self._client.download_label(parcel.label_url)
        except SendcloudAPIError as exc:
            raise SendcloudParcelError(str(exc)) from exc

    def cancel(self, order_id: int) -> None:
        parcel = self._parcels.for_order(order_id)
        if parcel is None:
            raise SendcloudParcelNotFoundError("No parcel for this order.")
        try:
            self._client.cancel_parcel(parcel.parcel_id)
        except SendcloudAPIError as exc:
            raise SendcloudParcelError(str(exc)) from exc
        self._parcels.delete(parcel)
        self._parcels.commit()

    @staticmethod
    def _apply(parcel: SendcloudParcelORM, data: Dict[str, Any]) -> None:
        carrier = data.get("carrier") or {}
        status = data.get("status") or {}
        parcel.carrier = (carrier.get("code") if isinstance(carrier, dict) else str(carrier)) or parcel.carrier
        parcel.tracking_number = data.get("tracking_number") or parcel.tracking_number
        parcel.tracking_url = data.get("tracking_url") or parcel.tracking_url
        parcel.label_url = _label_url(data) or parcel.label_url
        parcel.status_id = status.get("id", parcel.status_id)
        parcel.status_message = (status.get("message") or parcel.status_message or "")[:200] or None

    def apply_update(self, parcel: SendcloudParcelORM, data: Dict[str, Any]) -> SendcloudParcelORM:
        self._apply(parcel, data)
        self._parcels.commit()
        return parcel
