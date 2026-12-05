"""Return labels: the customer's prepaid label for a return, bought from Sendcloud by staff (orders and returns are read through ports)."""

import logging
from typing import Any, Callable, Dict, List, Optional, Protocol

from app.plugins.sendcloud.address import split_address
from app.plugins.sendcloud.client import SendcloudAPIError, SendcloudClient
from app.plugins.sendcloud.config import SendcloudConfig
from app.plugins.sendcloud.errors import SendcloudNotConfiguredError, SendcloudParcelError, SendcloudParcelNotFoundError
from app.plugins.sendcloud.models import SendcloudReturnLabelORM
from app.plugins.sendcloud.repository import SendcloudReturnLabelRepository
from app.services.tax.jurisdiction import EU_COUNTRIES

logger = logging.getLogger(__name__)

MIN_WEIGHT_KG = 0.001
LABEL_STATUSES = frozenset({"open"})  # the goods are still with the customer: afterwards a label is useless


class IReturnMailer(Protocol):
    def send(self, to: str, name: str, return_number: str, label: SendcloudReturnLabelORM, pdf: bytes, locale: Optional[str]) -> None: ...


def _address(name: str, line: str, postal_code: str, city: str, country: str,
             email: Optional[str] = None, phone: Optional[str] = None) -> Dict[str, Any]:
    street, number = split_address(line)
    body: Dict[str, Any] = {
        "name": name, "address_line_1": street, "postal_code": postal_code, "city": city, "country_code": (country or "").upper(),
    }
    if number:
        body["house_number"] = number
    if email:
        body["email"] = email
    if phone:
        body["phone_number"] = phone
    return body


def _returned_weight(order: Any, record: Any) -> float:
    """The order's weight scaled by the share of its units that comes back (the catalog weight is not kept per line)."""
    sold = sum(int(getattr(i, "quantity", 0) or 0) for i in getattr(order, "items", None) or [])
    back = sum(int(i.quantity or 0) for i in record.items or [])
    total = float(getattr(order, "total_weight", 0) or 0)
    return max(total * back / sold, MIN_WEIGHT_KG) if sold > 0 and back > 0 else MIN_WEIGHT_KG


def return_payload(order: Any, record: Any, config: SendcloudConfig) -> Dict[str, Any]:
    """The Sendcloud ``announce`` body: from the customer's address to the store's returns address."""
    country = (getattr(order, "shipping_country", None) or "").upper()
    weight = _returned_weight(order, record)
    body: Dict[str, Any] = {
        "from_address": _address(
            getattr(order, "shipping_name", None) or "", getattr(order, "shipping_address", None) or "",
            getattr(order, "shipping_postal_code", None) or "", getattr(order, "shipping_city", None) or "", country,
            email=getattr(order, "shipping_email", None) or None, phone=getattr(order, "shipping_phone", None) or None,
        ),
        "to_address": _address(config.return_name, config.return_address, config.return_postal_code, config.return_city, config.return_country),
        "ship_with": {"type": "shipping_option_code", "shipping_option_code": config.return_option_code},
        "weight": {"value": round(weight, 3), "unit": "kg"},
        "order_number": order.order_number,
        "external_reference": record.return_number,
    }
    if country and country not in EU_COUNTRIES:
        body["parcel_items"] = _parcel_items(order, record, weight)
    return body


def _parcel_items(order: Any, record: Any, weight: float) -> List[Dict[str, Any]]:
    """Customs lines, required by Sendcloud outside the EU."""
    units = max(sum(int(i.quantity or 0) for i in record.items or []), 1)
    currency = (getattr(order, "base_currency", None) or "EUR").upper()
    return [
        {
            "description": (i.product_name or "Goods")[:100], "quantity": int(i.quantity or 1),
            "weight": {"value": round(max(weight / units, MIN_WEIGHT_KG), 3), "unit": "kg"},
            "price": {"value": float(i.unit_amount or 0), "currency": currency}, "sku": i.sku,
        }
        for i in record.items or []
    ]


def _missing(body: Dict[str, Any]) -> List[str]:
    missing = [f"customer {k}" for k in ("name", "address_line_1", "postal_code", "city", "country_code") if not body["from_address"].get(k)]
    return missing


def carrier_of(details: Dict[str, Any]) -> Optional[str]:
    """The carrier is the prefix of the shipping option code (``dpd:return/return``)."""
    code = str((details.get("shipping_option") or {}).get("code") or "")
    return code.split(":", 1)[0] or None


def label_link(details: Dict[str, Any]) -> Optional[str]:
    label = details.get("label") or {}
    normal = label.get("normal_printer") or []
    return label.get("label_printer") or (normal[0] if normal else None)


class ReturnLabelService:
    def __init__(
        self,
        client: SendcloudClient,
        config: SendcloudConfig,
        labels: SendcloudReturnLabelRepository,
        return_reader: Callable[[int], Any],
        order_reader: Callable[[int], Any],
        mailer: Optional[IReturnMailer] = None,
        locale_of: Callable[[Any], Optional[str]] = lambda order: None,
    ):
        self._client, self._config, self._labels = client, config, labels
        self._returns, self._orders, self._mailer, self._locale_of = return_reader, order_reader, mailer, locale_of

    def label_of(self, return_id: int) -> Optional[SendcloudReturnLabelORM]:
        return self._labels.for_return(return_id)

    def create(self, return_id: int) -> SendcloudReturnLabelORM:
        """Idempotent: a return that already has a label gets that label back."""
        if not self._config.can_make_returns:
            raise SendcloudNotConfiguredError("Set the Sendcloud keys, the return shipping option and the returns address in the plugin settings.")
        existing = self._labels.for_return(return_id)
        if existing is not None:
            return existing
        record = self._returns(return_id)
        if record is None:
            raise SendcloudParcelNotFoundError("Return not found.")
        if record.status not in LABEL_STATUSES:
            raise SendcloudParcelError("A return label can be created only while the return is open.")
        order = self._orders(record.order_id)
        body = return_payload(order, record, self._config)
        missing = _missing(body)
        if missing:
            raise SendcloudParcelError("The order is missing: " + ", ".join(missing) + ".")
        try:
            created = self._client.create_return(body)
        except SendcloudAPIError as exc:
            raise SendcloudParcelError(str(exc)) from exc
        if not created.get("return_id"):
            raise SendcloudParcelError("Invalid response from Sendcloud.")
        label = self._labels.add(SendcloudReturnLabelORM(
            return_id=return_id, sendcloud_return_id=int(created["return_id"]), parcel_id=created.get("parcel_id"),
        ))
        self._refresh(label)  # the return is bought: a failing lookup must not hide it (label_pdf retries)
        self._labels.commit()
        return label

    def _refresh(self, label: SendcloudReturnLabelORM) -> None:
        try:
            details = self._client.get_return(label.sendcloud_return_id)
        except SendcloudAPIError:
            logger.warning("Return %s was announced but its details could not be read yet.", label.return_id, exc_info=True)
            return
        label.carrier = carrier_of(details) or label.carrier
        label.tracking_number = details.get("tracking_number") or label.tracking_number
        label.tracking_url = details.get("tracking_url") or label.tracking_url
        label.label_url = label_link(details) or label.label_url

    def pdf(self, return_id: int) -> bytes:
        label = self._labels.for_return(return_id)
        if label is None:
            raise SendcloudParcelNotFoundError("No label for this return.")
        if not label.label_url:
            self._refresh(label)
            self._labels.commit()
        if not label.label_url:
            raise SendcloudParcelNotFoundError("The carrier has not issued the label yet. Try again in a moment.")
        try:
            return self._client.download_label(label.label_url)
        except SendcloudAPIError as exc:
            raise SendcloudParcelError(str(exc)) from exc

    def email(self, return_id: int) -> bool:
        """Send the label to the customer. ``False`` when it cannot be sent (no mailer, address or label yet); never raises on delivery."""
        label = self._labels.for_return(return_id)
        record = self._returns(return_id)
        if label is None or record is None or self._mailer is None:
            return False
        order = self._orders(record.order_id)
        to = getattr(order, "shipping_email", None)
        if not to:
            return False
        try:
            pdf = self.pdf(return_id)
            self._mailer.send(to, getattr(order, "shipping_name", None) or "", record.return_number, label, pdf, self._locale_of(order))
        except Exception:
            logger.warning("The return label of %s could not be emailed.", record.return_number, exc_info=True)
            return False
        from app.core.utils import utc_now
        label.emailed_at = utc_now()
        self._labels.commit()
        return True
