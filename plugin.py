from typing import Any, Dict, List, Optional

from fastapi import APIRouter

from app.core.i18n import N_
from app.core.plugins import BasePlugin
from app.repositories.settings import SettingsRepository
from app.plugins.sendcloud.config import PUBLIC_KEY_KEY, RETURN_ADDRESS_KEY, RETURN_CITY_KEY, RETURN_COUNTRY_KEY, RETURN_NAME_KEY, RETURN_OPTION_KEY, RETURN_POSTAL_CODE_KEY, SECRET_KEY_KEY, SENDER_ADDRESS_KEY, SHIPPING_METHOD_KEY, USE_RATES_KEY
from app.plugins.sendcloud.client import SendcloudClient
from app.plugins.sendcloud.config import SendcloudConfig
from app.plugins.sendcloud.models import SendcloudParcelORM, SendcloudReturnLabelORM
from app.plugins.sendcloud.pickup_points import pickup_points_near
from app.plugins.sendcloud.rates import SendcloudRates
from app.plugins.sendcloud.repository import SendcloudParcelRepository
from app.plugins.sendcloud.router import MANAGE_PERMISSION, router as sendcloud_router

ORDER_PANEL_TEMPLATE = "sendcloud/templates/order_label_overlay.jinja2"
RETURN_PANEL_TEMPLATE = "sendcloud/templates/return_label_overlay.jinja2"


class SendcloudPlugin(BasePlugin):
    """Shipping labels, carrier tracking numbers and delivery updates through Sendcloud."""

    id = "sendcloud"
    name = "Sendcloud"
    version = "1.0.0"
    description = "Buy carrier labels for orders from the back office and keep tracking and delivery status in sync."
    author = "ZenShop Team"

    def get_models(self) -> List[Any]:
        return [SendcloudParcelORM, SendcloudReturnLabelORM]

    def get_api_router(self) -> Optional[APIRouter]:
        return sendcloud_router

    def get_backoffice_overlays(self) -> List[Dict[str, str]]:
        return [
            {"template": ORDER_PANEL_TEMPLATE, "permission": MANAGE_PERMISSION},
            {"template": RETURN_PANEL_TEMPLATE, "permission": MANAGE_PERMISSION},
        ]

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

    def get_shipping_rate(self, country: str, postal_code: str, weight: float, volume: float, session: Any) -> Optional[Dict[str, Any]]:
        """The Sendcloud price of the configured shipping method to ``country`` (only when the store opted in)."""
        store = SettingsRepository(session).get_settings(1)
        config = SendcloudConfig.from_settings(getattr(store, "extra_settings", None) or {})
        if not config.can_quote_rates:
            return None
        return self._rates_for(config).rate(country, max(float(weight), 0.001))

    def _rates_for(self, config: SendcloudConfig) -> SendcloudRates:
        """One rate cache per (keys, method), shared by every checkout request of the process."""
        key = (config.public_key, config.shipping_method_id)
        cached = getattr(self, "_rates", None)
        if cached is None or cached[0] != key:
            cached = (key, SendcloudRates(SendcloudClient(config), config.shipping_method_id))
            self._rates = cached
        return cached[1]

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
            {
                "key": RETURN_OPTION_KEY,
                "label": N_("Return shipping option code"),
                "type": "text",
                "default": "",
                "description": N_("Optional. Sendcloud shipping option used for return labels (e.g. dpd:return/return). Together with the returns address below it lets staff create a prepaid return label for a customer."),
            },
            {
                "key": RETURN_NAME_KEY,
                "label": N_("Returns address: name"),
                "type": "text",
                "default": "",
                "description": N_("Name or company that receives returned parcels."),
            },
            {
                "key": RETURN_ADDRESS_KEY,
                "label": N_("Returns address: street and number"),
                "type": "text",
                "default": "",
                "description": N_("Street and house number where returned parcels are sent."),
            },
            {
                "key": RETURN_POSTAL_CODE_KEY,
                "label": N_("Returns address: postal code"),
                "type": "text",
                "default": "",
                "description": N_("Postal code of the returns address."),
            },
            {
                "key": RETURN_CITY_KEY,
                "label": N_("Returns address: city"),
                "type": "text",
                "default": "",
                "description": N_("City of the returns address."),
            },
            {
                "key": RETURN_COUNTRY_KEY,
                "label": N_("Returns address: country"),
                "type": "text",
                "default": "",
                "description": N_("Two-letter ISO country code of the returns address (e.g. IT)."),
            },
            {
                "key": USE_RATES_KEY,
                "label": N_("Use Sendcloud rates at checkout"),
                "type": "boolean",
                "default": False,
                "description": N_("Charge customers the price of the shipping method above to their country instead of the store's weight tiers (free-shipping threshold and store pickup still apply). The Sendcloud price must be in the store currency."),
            },
        ]
