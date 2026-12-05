from typing import Any, Dict, List, Optional

from fastapi import APIRouter

from app.core.i18n import N_
from app.core.plugins import BasePlugin
from app.repositories.settings import SettingsRepository
from app.plugins.sendcloud.config import PUBLIC_KEY_KEY, SECRET_KEY_KEY, SENDER_ADDRESS_KEY, SHIPPING_METHOD_KEY
from app.plugins.sendcloud.client import SendcloudClient
from app.plugins.sendcloud.config import SendcloudConfig
from app.plugins.sendcloud.models import SendcloudParcelORM
from app.plugins.sendcloud.pickup_points import pickup_points_near
from app.plugins.sendcloud.repository import SendcloudParcelRepository
from app.plugins.sendcloud.router import MANAGE_PERMISSION, router as sendcloud_router

ORDER_PANEL_TEMPLATE = "sendcloud/templates/order_label_overlay.jinja2"


class SendcloudPlugin(BasePlugin):
    """Shipping labels, carrier tracking numbers and delivery updates through Sendcloud."""

    id = "sendcloud"
    name = "Sendcloud"
    version = "1.0.0"
    description = "Buy carrier labels for orders from the back office and keep tracking and delivery status in sync."
    author = "ZenShop Team"

    def get_models(self) -> List[Any]:
        return [SendcloudParcelORM]

    def get_api_router(self) -> Optional[APIRouter]:
        return sendcloud_router

    def get_backoffice_overlays(self) -> List[Dict[str, str]]:
        return [{"template": ORDER_PANEL_TEMPLATE, "permission": MANAGE_PERMISSION}]

    def get_shipment_tracking(self, order_id: int, session: Any) -> Optional[Dict[str, str]]:
        """Carrier and tracking of the order's parcel, for the "order shipped" email."""
        parcel = SendcloudParcelRepository(session).for_order(order_id)
        if parcel is None or not parcel.tracking_number:
            return None
        return {
            "carrier_name": (parcel.carrier or "").upper(),
            "tracking_code": parcel.tracking_number,
            "tracking_url": parcel.tracking_url or "",
        }

    def get_pickup_points(self, country: str, postal_code: str, session: Any) -> List[Dict[str, Any]]:
        """Service points near the address, for the checkout's pickup point chooser (none until the keys are set)."""
        store = SettingsRepository(session).get_settings(1)
        config = SendcloudConfig.from_settings(getattr(store, "extra_settings", None) or {})
        if not config.configured:
            return []
        return pickup_points_near(SendcloudClient(config), country, postal_code)

    def get_extra_settings_schema(self) -> List[Dict[str, Any]]:
        return [
            {
                "key": PUBLIC_KEY_KEY,
                "label": N_("Sendcloud public key"),
                "type": "text",
                "default": "",
                "description": N_("Public key of your Sendcloud API integration (Settings > Integrations). Stored encrypted."),
            },
            {
                "key": SECRET_KEY_KEY,
                "label": N_("Sendcloud secret key"),
                "type": "text",
                "default": "",
                "description": N_("Secret key of the same integration. It also signs the webhooks. Stored encrypted."),
            },
            {
                "key": SHIPPING_METHOD_KEY,
                "label": N_("Shipping method ID"),
                "type": "text",
                "default": "",
                "description": N_("Numeric ID of the Sendcloud shipping method (carrier and service) labels are bought with."),
            },
            {
                "key": SENDER_ADDRESS_KEY,
                "label": N_("Sender address ID"),
                "type": "text",
                "default": "",
                "description": N_("Optional. Numeric ID of the Sendcloud sender address to ship from; empty uses your default."),
            },
        ]
