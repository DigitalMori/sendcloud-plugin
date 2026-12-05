import json
from types import SimpleNamespace

import httpx
import pytest

from app.plugins.sendcloud.address import split_address
from app.plugins.sendcloud.client import SendcloudAPIError, SendcloudClient, sign
from app.plugins.sendcloud.config import SendcloudConfig
from app.plugins.sendcloud.errors import SendcloudNotConfiguredError, SendcloudParcelError
from app.plugins.sendcloud.models import SendcloudParcelORM
from app.plugins.sendcloud.service import ParcelService, parcel_payload
from app.plugins.sendcloud.webhooks import SendcloudWebhookHandler

CONFIG = SendcloudConfig(public_key="pub", secret_key="sec", shipping_method_id=8, sender_address_id=3)


def _order(**kw):
    base = dict(id=5, order_number="ZS-5", status="processing", delivery_method="shipping", shipping_name="Mario Rossi",
                shipping_address="Via Roma 12/A", shipping_city="Milano", shipping_postal_code="20100", shipping_country="it",
                shipping_phone="123", shipping_email="m@x.it", total_weight=0.0)
    base.update(kw)
    return SimpleNamespace(**base)


class FakeParcels:
    def __init__(self):
        self.rows = {}
    def for_order(self, oid): return self.rows.get(oid)
    def by_parcel_id(self, pid): return next((p for p in self.rows.values() if p.parcel_id == pid), None)
    def add(self, p): self.rows[p.order_id] = p; return p
    def delete(self, p): self.rows.pop(p.order_id, None)
    def commit(self): pass


class FakeOrders:
    def __init__(self): self.calls = []
    def update_status(self, oid, status, user=None): self.calls.append((oid, status))


PARCEL = {"id": 99, "tracking_number": "TRK1", "tracking_url": "https://t.sendcloud.sc/x", "carrier": {"code": "brt"},
          "label": {"label_printer": "https://panel.sendcloud.sc/l.pdf"}, "status": {"id": 1000, "message": "Ready to send"}}


def _client(handler):
    return SendcloudClient(CONFIG, transport=httpx.MockTransport(handler))


@pytest.mark.parametrize("line,expected", [
    ("Via Roma 12/A", ("Via Roma", "12/A")), ("Via Roma, 12", ("Via Roma", "12")),
    ("12 Baker Street", ("Baker Street", "12")), ("Piazza Duomo", ("Piazza Duomo", "")), ("", ("", "")),
])
def test_split_address(line, expected):
    assert split_address(line) == expected


def test_payload_has_minimum_weight_house_number_and_shipment():
    p = parcel_payload(_order(), CONFIG)
    assert p["weight"] == "0.001" and p["house_number"] == "12/A" and p["country"] == "IT"
    assert p["shipment"] == {"id": 8} and p["sender_address"] == 3 and p["request_label"] is True


def test_signature_roundtrip():
    c = SendcloudClient(CONFIG)
    assert c.valid_signature(b"{}", sign(b"{}", "sec"))
    assert not c.valid_signature(b"{}", sign(b"{}", "other"))
    assert not c.valid_signature(b"{}", None)


def test_label_download_refuses_foreign_hosts():
    with pytest.raises(SendcloudAPIError):
        _client(lambda r: httpx.Response(200)).download_label("https://evil.example/l.pdf")
    with pytest.raises(SendcloudAPIError):
        _client(lambda r: httpx.Response(200)).download_label("http://panel.sendcloud.sc/l.pdf")


def _service(handler, orders=None, order=None, config=CONFIG):
    parcels = FakeParcels()
    return ParcelService(_client(handler), config, parcels, lambda oid: order or _order(), orders=orders), parcels


def test_create_label_stores_tracking_and_marks_shipped_once():
    seen = []
    def handler(req):
        seen.append(json.loads(req.content))
        return httpx.Response(200, json={"parcel": PARCEL})
    orders = FakeOrders()
    service, parcels = _service(handler, orders)
    first = service.create_label(5)
    again = service.create_label(5)
    assert first is again and len(seen) == 1
    assert (first.tracking_number, first.carrier, first.parcel_id) == ("TRK1", "brt", 99)
    assert orders.calls == [(5, "shipped")]


def test_create_label_needs_configuration_and_a_courier_order():
    service, _ = _service(lambda r: httpx.Response(200, json={"parcel": PARCEL}), config=SendcloudConfig("p", "s"))
    with pytest.raises(SendcloudNotConfiguredError):
        service.create_label(5)
    service, _ = _service(lambda r: httpx.Response(200), order=_order(delivery_method="store_pickup"))
    with pytest.raises(SendcloudParcelError):
        service.create_label(5)
    service, _ = _service(lambda r: httpx.Response(200), order=_order(shipping_city=""))
    with pytest.raises(SendcloudParcelError, match="city"):
        service.create_label(5)


def test_sendcloud_error_is_reported_without_storing_a_parcel():
    service, parcels = _service(lambda r: httpx.Response(400, json={"error": {"message": "Invalid postal code"}}))
    with pytest.raises(SendcloudParcelError, match="Invalid postal code"):
        service.create_label(5)
    assert parcels.rows == {}


def _webhook(orders=None, status="shipped"):
    handler_http = lambda r: httpx.Response(200, json={"parcel": PARCEL})
    service, parcels = _service(handler_http, orders)
    service.create_label(5)
    return SendcloudWebhookHandler(_client(handler_http), parcels, service, orders=orders, order_status=lambda oid: status), parcels


def _payload(status_id):
    return {"action": "parcel_status_changed", "parcel": {"id": 99, "status": {"id": status_id, "message": "x"}}}


def test_webhook_rejects_bad_signature_and_ignores_unknown_parcels():
    h, _ = _webhook()
    assert h.handle(b"{}", "bad", _payload(1)) == "invalid"
    body = b"{}"
    assert h.handle(body, sign(body, "sec"), {"action": "other"}) == "ignored"
    assert h.handle(body, sign(body, "sec"), {"action": "parcel_status_changed", "parcel": {"id": 1}}) == "ignored"


def test_delivery_completes_a_shipped_order_only():
    orders = FakeOrders()
    h, parcels = _webhook(orders)
    orders.calls.clear()
    body = b"{}"
    assert h.handle(body, sign(body, "sec"), _payload(11)) == "updated"
    assert orders.calls == [(5, "completed")]
    assert parcels.rows[5].status_id == 11
    other = FakeOrders()
    h2, _ = _webhook(other, status="cancelled")
    other.calls.clear()
    h2.handle(body, sign(body, "sec"), _payload(11))
    assert other.calls == []


@pytest.mark.parametrize("code", ["it", "de", "es", "fr"])
def test_every_visible_string_is_translated(code):
    import re
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    found = set(re.findall(r'N_\("((?:[^"\\]|\\.)*)"\)', (root / "plugin.py").read_text(encoding="utf-8")))
    for name in ("service.py", "client.py"):
        found |= set(re.findall(r'(?:Error|Violation)\(\s*"((?:[^"\\]|\\.)*)"[,)]', (root / name).read_text(encoding="utf-8")))
    catalog = json.loads((root / "locales" / f"{code}.json").read_text(encoding="utf-8"))
    assert not sorted(s for s in found if s not in catalog)


def test_tracking_hook_and_overlay_are_declared():
    from app.plugins.sendcloud.plugin import SendcloudPlugin
    plugin = SendcloudPlugin()
    assert plugin.get_backoffice_overlays()[0]["permission"] == "orders:manage"
    from app.core.plugin_contracts import ShipmentTrackingProvider
    assert isinstance(plugin, ShipmentTrackingProvider)


def test_parcel_payload_targets_the_chosen_service_point():
    point = {"provider": "sendcloud", "id": "4711", "name": "Locker"}
    assert parcel_payload(_order(pickup_point=point), CONFIG)["to_service_point"] == 4711
    assert "to_service_point" not in parcel_payload(_order(pickup_point=dict(point, provider="other")), CONFIG)
    assert "to_service_point" not in parcel_payload(_order(), CONFIG)


def test_service_points_are_mapped_to_neutral_points():
    from app.plugins.sendcloud.pickup_points import pickup_points_near

    class Source:
        def service_points(self, country, postal_code, carrier="", limit=20):
            return [{"id": 1, "name": "A", "street": "Via Roma", "house_number": "3", "city": "Milano",
                     "postal_code": "20100", "carrier": "dhl", "distance": 250},
                    {"id": 2, "is_active": False}, {"name": "no id"}]

    found = pickup_points_near(Source(), "IT", "20100")
    assert found == [{"id": "1", "carrier": "dhl", "name": "A", "address": "Via Roma 3", "city": "Milano",
                      "postal_code": "20100", "distance_m": 250}]


def test_client_asks_the_service_points_api():
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        return httpx.Response(200, json=[{"id": 1}])

    client = SendcloudClient(CONFIG, transport=httpx.MockTransport(handler))
    assert client.service_points("IT", "20100") == [{"id": 1}]
    assert seen["url"].startswith("https://servicepoints.sendcloud.sc/api/v2/service-points?")
    assert "country=it" in seen["url"]


# ---- checkout rates ---------------------------------------------------------------

from app.plugins.sendcloud.rates import CACHE_SECONDS, SendcloudRates

_METHOD = {"id": 8, "name": "DHL Parcel 0-5kg", "min_weight": "0.001", "max_weight": "5.000",
           "countries": [{"iso_2": "DE", "price": 6.1}, {"iso_2": "IT", "price": 4.2}]}


class _Methods:
    def __init__(self, methods):
        self.methods, self.calls = methods, 0

    def shipping_methods(self, to_country):
        self.calls += 1
        return self.methods


def test_rate_is_the_price_of_the_configured_method_to_the_country():
    rates = SendcloudRates(_Methods([{"id": 9}, _METHOD]), 8)
    assert rates.rate("de", 1.0) == {"cost": 6.1, "label": "DHL Parcel 0-5kg"}


def test_no_rate_for_other_methods_countries_or_weights():
    assert SendcloudRates(_Methods([{"id": 9}]), 8).rate("DE", 1.0) is None
    assert SendcloudRates(_Methods([_METHOD]), 8).rate("FR", 1.0) is None
    assert SendcloudRates(_Methods([_METHOD]), 8).rate("DE", 7.0) is None
    assert SendcloudRates(_Methods([dict(_METHOD, countries=[{"iso_2": "DE", "price": "n/a"}])]), 8).rate("DE", 1.0) is None


def test_rates_are_cached_per_country_for_a_while():
    source, now = _Methods([_METHOD]), [0.0]
    rates = SendcloudRates(source, 8, clock=lambda: now[0])
    rates.rate("DE", 1.0), rates.rate("DE", 2.0)
    assert source.calls == 1
    now[0] = CACHE_SECONDS + 1
    rates.rate("DE", 1.0)
    assert source.calls == 2


def test_the_client_lists_shipping_methods_of_a_country():
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        return httpx.Response(200, json={"shipping_methods": [{"id": 8}, "junk"]})

    client = SendcloudClient(CONFIG, transport=httpx.MockTransport(handler))
    assert client.shipping_methods("de") == [{"id": 8}]
    assert seen["url"].startswith("https://panel.sendcloud.sc/api/v2/shipping_methods?") and "to_country=DE" in seen["url"]


def test_rates_are_opt_in():
    base = {"sendcloud_api_key": "", "sendcloud_api_secret": "", "sendcloud_shipping_method_id": "8"}
    assert not SendcloudConfig.from_settings(base).use_rates
    assert SendcloudConfig.from_settings({**base, "sendcloud_use_rates": True}).use_rates is True
