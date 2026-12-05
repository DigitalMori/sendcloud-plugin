"""Sendcloud webhooks: signed ``parcel_status_changed`` notifications update the stored parcel and the order."""

import logging
from typing import Any, Callable, Dict, Optional

from app.plugins.sendcloud.client import SendcloudClient
from app.plugins.sendcloud.repository import SendcloudParcelRepository
from app.plugins.sendcloud.service import DELIVERED_STATUS_ID, IOrderStatusChanger, ParcelService

logger = logging.getLogger(__name__)

STATUS_ACTION = "parcel_status_changed"


class SendcloudWebhookHandler:
    def __init__(
        self,
        client: SendcloudClient,
        parcels: SendcloudParcelRepository,
        service: ParcelService,
        orders: Optional[IOrderStatusChanger] = None,
        order_status: Optional[Callable[[int], Optional[str]]] = None,
    ):
        self._client = client
        self._parcels = parcels
        self._service = service
        self._orders = orders
        self._order_status = order_status

    def handle(self, body: bytes, signature: Optional[str], payload: Dict[str, Any]) -> str:
        """``"invalid"`` (bad signature), ``"ignored"`` or ``"updated"``."""
        if not self._client.valid_signature(body, signature):
            return "invalid"
        if payload.get("action") != STATUS_ACTION:
            return "ignored"
        data = payload.get("parcel") or {}
        try:
            parcel_id = int(data.get("id"))
        except (TypeError, ValueError):
            return "ignored"
        parcel = self._parcels.by_parcel_id(parcel_id)
        if parcel is None:
            return "ignored"
        self._service.apply_update(parcel, data)
        if parcel.status_id == DELIVERED_STATUS_ID:
            self._complete(parcel.order_id)
        return "updated"

    def _complete(self, order_id: int) -> None:
        if self._orders is None or (self._order_status and self._order_status(order_id) != "shipped"):
            return
        try:
            self._orders.update_status(order_id, "completed", None)
        except Exception:
            logger.warning("Order %s could not be completed after delivery.", order_id, exc_info=True)
