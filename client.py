"""Minimal Sendcloud REST client (API v2, HTTP Basic with the integration's public and secret key)."""

import hashlib
import hmac
import logging
from typing import Any, Dict, List, Optional

import httpx

from app.core.security import safe_compare
from app.plugins.sendcloud.config import SendcloudConfig

logger = logging.getLogger(__name__)

SENDCLOUD_API_BASE = "https://panel.sendcloud.sc/api/v2"
SENDCLOUD_V3_BASE = "https://panel.sendcloud.sc/api/v3"
SERVICE_POINTS_API_BASE = "https://servicepoints.sendcloud.sc/api/v2"
SIGNATURE_HEADER = "Sendcloud-Signature"
TIMEOUT_SECONDS = 20.0


class SendcloudAPIError(Exception):
    def __init__(self, message: str, status_code: Optional[int] = None):
        super().__init__(message)
        self.status_code = status_code


def sign(body: bytes, secret: str) -> str:
    """HMAC-SHA256 hex digest Sendcloud puts in the ``Sendcloud-Signature`` header."""
    return hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


class SendcloudClient:
    def __init__(self, config: SendcloudConfig, transport: Optional[httpx.BaseTransport] = None):
        self._config = config
        self._transport = transport

    @property
    def is_configured(self) -> bool:
        return self._config.configured

    def valid_signature(self, body: bytes, header: Optional[str]) -> bool:
        if not self._config.secret_key or not header:
            return False
        return safe_compare(header.strip().lower(), sign(body, self._config.secret_key))

    def _http(self) -> httpx.Client:
        return httpx.Client(
            auth=(self._config.public_key, self._config.secret_key),
            timeout=TIMEOUT_SECONDS,
            transport=self._transport,
            headers={"Accept": "application/json"},
        )

    @staticmethod
    def _error_message(response: httpx.Response) -> str:
        try:
            body = response.json()
            errors = body.get("errors") if isinstance(body, dict) else None  # API v3: a list of errors
            if isinstance(errors, list) and errors and isinstance(errors[0], dict):
                first = errors[0]
                message = first.get("detail") or first.get("message") or first.get("title")
            else:
                error = (body.get("error") if isinstance(body, dict) else None) or {}
                message = error.get("message") if isinstance(error, dict) else str(error)
        except ValueError:
            message = None
        return str(message or f"Sendcloud answered {response.status_code}.")

    def _request(self, method: str, path: str, base: str = SENDCLOUD_API_BASE, **kwargs: Any) -> Any:
        if not self.is_configured:
            raise SendcloudAPIError("Sendcloud is not configured.")
        try:
            with self._http() as http:
                response = http.request(method, f"{base}{path}", **kwargs)
        except httpx.HTTPError as exc:
            logger.warning("Sendcloud request failed: %s", exc.__class__.__name__)
            raise SendcloudAPIError("Could not reach Sendcloud.") from exc
        if response.status_code >= 400:
            raise SendcloudAPIError(self._error_message(response), response.status_code)
        try:
            return response.json()
        except ValueError as exc:
            raise SendcloudAPIError("Invalid response from Sendcloud.", response.status_code) from exc

    def service_points(self, country: str, postal_code: str, carrier: str = "", limit: int = 20) -> List[Dict[str, Any]]:
        """Pickup points nearest to a postal code (the service points API answers a bare list)."""
        params: Dict[str, Any] = {"country": country.lower(), "postal_code": postal_code}
        if carrier:
            params["carrier"] = carrier
        found = self._request("GET", "/service-points", base=SERVICE_POINTS_API_BASE, params=params)
        return [point for point in found if isinstance(point, dict)][:limit] if isinstance(found, list) else []

    def shipping_methods(self, to_country: str) -> List[Dict[str, Any]]:
        """The shipping methods of the account that deliver to ``to_country`` (each lists its price per country)."""
        found = self._request("GET", "/shipping_methods", params={"to_country": to_country.upper()})
        methods = found.get("shipping_methods") if isinstance(found, dict) else None
        return [m for m in methods if isinstance(m, dict)] if isinstance(methods, list) else []

    def create_return(self, body: Dict[str, Any]) -> Dict[str, Any]:
        """Announce a return now (the synchronous endpoint waits for the carrier): ``return_id`` and ``parcel_id``."""
        found = self._request("POST", "/returns/announce-synchronously", base=SENDCLOUD_V3_BASE, json=body)
        return found if isinstance(found, dict) else {}

    def get_return(self, return_id: int) -> Dict[str, Any]:
        """The return with its tracking and label links (empty until the carrier announced it)."""
        found = self._request("GET", f"/returns/{int(return_id)}", base=SENDCLOUD_V3_BASE)
        return found if isinstance(found, dict) else {}

    def create_parcel(self, parcel: Dict[str, Any]) -> Dict[str, Any]:
        return self._request("POST", "/parcels", json={"parcel": parcel}).get("parcel") or {}

    def get_parcel(self, parcel_id: int) -> Dict[str, Any]:
        return self._request("GET", f"/parcels/{int(parcel_id)}").get("parcel") or {}

    def cancel_parcel(self, parcel_id: int) -> None:
        self._request("POST", f"/parcels/{int(parcel_id)}/cancel")

    def download_label(self, url: str) -> bytes:
        """Fetch a label PDF. Only Sendcloud's own HTTPS hosts are followed (the URL comes from an API response)."""
        if not _is_sendcloud_url(url):
            raise SendcloudAPIError("Unexpected label location.")
        try:
            with self._http() as http:
                response = http.get(url, headers={"Accept": "application/pdf"})
        except httpx.HTTPError as exc:
            raise SendcloudAPIError("Could not reach Sendcloud.") from exc
        if response.status_code >= 400:
            raise SendcloudAPIError(self._error_message(response), response.status_code)
        return response.content


def _is_sendcloud_url(url: str) -> bool:
    from urllib.parse import urlsplit
    parts = urlsplit(url or "")
    host = (parts.hostname or "").lower()
    return parts.scheme == "https" and (host == "sendcloud.sc" or host.endswith(".sendcloud.sc"))
