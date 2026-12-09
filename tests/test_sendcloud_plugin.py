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
    assert not c.valid_signature(b"{}", "é")       # non-ASCII text made hmac.compare_digest raise TypeError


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
    for name in ("service.py", "client.py", "return_labels.py"):
        found |= set(re.findall(r'(?:Error|Violation)\(\s*"((?:[^"\\]|\\.)*)"[,)]', (root / name).read_text(encoding="utf-8")))
    for name, pattern in (("templates/return_label_overlay.jinja2", r"_\('((?:[^'\\]|\\.)*)'\)"), ("return_label_mail.py", r'\bt\("((?:[^"\\]|\\.)*)"\)')):
        found |= set(re.findall(pattern, (root / name).read_text(encoding="utf-8")))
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


# ---- return labels ----------------------------------------------------------------

from app.plugins.sendcloud.models import SendcloudReturnLabelORM
from app.plugins.sendcloud.return_label_mail import ReturnLabelMailer
from app.plugins.sendcloud.return_labels import ReturnLabelService, carrier_of, label_link, return_payload

RETURN_CONFIG = SendcloudConfig(
    public_key="pub", secret_key="sec", shipping_method_id=8, return_option_code="dpd:return/return",
    return_name="Zen Returns", return_address="Via Roma 100", return_postal_code="20100", return_city="Milano", return_country="IT",
)


def _return_order(**kw):
    items = [SimpleNamespace(quantity=2), SimpleNamespace(quantity=2)]
    return _order(items=items, total_weight=4.0, order_number="ZS-5", base_currency="EUR", **kw)


def _record(status="open", quantity=1):
    line = SimpleNamespace(quantity=quantity, product_name="Mug", sku="M1", unit_amount=9.5)
    return SimpleNamespace(id=3, order_id=5, return_number="RET-1", status=status, items=[line])


def test_return_payload_goes_from_the_customer_to_the_returns_address():
    body = return_payload(_return_order(), _record(), RETURN_CONFIG)
    assert body["from_address"] == {"name": "Mario Rossi", "address_line_1": "Via Roma", "house_number": "12/A", "postal_code": "20100",
                                    "city": "Milano", "country_code": "IT", "email": "m@x.it", "phone_number": "123"}
    assert body["to_address"]["name"] == "Zen Returns" and body["to_address"]["country_code"] == "IT"
    assert body["ship_with"] == {"type": "shipping_option_code", "shipping_option_code": "dpd:return/return"}
    assert body["weight"] == {"value": 1.0, "unit": "kg"}  # 1 of 4 units of a 4 kg order
    assert body["external_reference"] == "RET-1" and "parcel_items" not in body  # inside the EU


def test_customs_lines_are_added_outside_the_eu():
    body = return_payload(_return_order(shipping_country="ch"), _record(quantity=2), RETURN_CONFIG)
    assert body["parcel_items"][0]["quantity"] == 2 and body["parcel_items"][0]["price"] == {"value": 9.5, "currency": "EUR"}


def test_carrier_and_label_are_read_from_the_return():
    details = {"shipping_option": {"code": "dpd:return/return"}, "label": {"label_printer": "https://panel.sendcloud.sc/l6", "normal_printer": ["https://panel.sendcloud.sc/a4"]}}
    assert carrier_of(details) == "dpd" and label_link(details) == "https://panel.sendcloud.sc/l6"
    assert label_link({"label": {"normal_printer": ["https://panel.sendcloud.sc/a4"]}}) == "https://panel.sendcloud.sc/a4"
    assert carrier_of({}) is None and label_link({}) is None


class FakeLabels:
    def __init__(self):
        self.rows = {}
        self.commits = 0

    def for_return(self, return_id):
        return self.rows.get(return_id)

    def add(self, row):
        self.rows[row.return_id] = row
        return row

    def commit(self):
        self.commits += 1


class FakeReturnClient:
    def __init__(self, details=None, fail_details=False):
        self.created, self.details, self.fail_details, self.downloads = [], details, fail_details, []

    def create_return(self, body):
        self.created.append(body)
        return {"return_id": 77, "parcel_id": 88, "multi_collo_ids": []}

    def get_return(self, return_id):
        if self.fail_details:
            raise SendcloudAPIError("down")
        return self.details if self.details is not None else {
            "shipping_option": {"code": "dpd:return/return"}, "tracking_number": "T1", "tracking_url": "https://t.example/T1",
            "label": {"label_printer": "https://panel.sendcloud.sc/api/v3/parcels/88/documents/label"}}

    def download_label(self, url):
        self.downloads.append(url)
        return b"%PDF"


class FakeMailer:
    def __init__(self, fail=False):
        self.sent, self.fail = [], fail

    def send(self, to, name, return_number, label, pdf, locale):
        if self.fail:
            raise RuntimeError("smtp")
        self.sent.append((to, return_number, pdf))


def _return_service(client=None, record=None, mailer=None, config=RETURN_CONFIG, order=None):
    labels = FakeLabels()
    record = record or _record()
    service = ReturnLabelService(client or FakeReturnClient(), config, labels, lambda _id: record, lambda _id: order or _return_order(), mailer)
    return service, labels


def test_creating_a_return_label_stores_tracking_and_is_idempotent():
    client = FakeReturnClient()
    service, labels = _return_service(client)
    label = service.create(3)
    assert (label.sendcloud_return_id, label.parcel_id, label.carrier, label.tracking_number) == (77, 88, "dpd", "T1")
    assert service.create(3) is label and len(client.created) == 1


def test_only_an_open_return_gets_a_label():
    service, _ = _return_service(record=_record(status="inspected"))
    with pytest.raises(SendcloudParcelError, match="open"):
        service.create(3)


def test_an_unconfigured_plugin_cannot_make_return_labels():
    service, _ = _return_service(config=SendcloudConfig(public_key="pub", secret_key="sec", shipping_method_id=8))
    with pytest.raises(SendcloudNotConfiguredError):
        service.create(3)


def test_an_order_without_an_address_is_refused():
    service, _ = _return_service(order=_return_order(shipping_city=""))
    with pytest.raises(SendcloudParcelError, match="city"):
        service.create(3)


def test_the_label_is_kept_when_the_carrier_details_are_not_ready():
    client = FakeReturnClient(fail_details=True)
    service, labels = _return_service(client)
    label = service.create(3)
    assert label.sendcloud_return_id == 77 and label.label_url is None
    client.fail_details = False
    assert service.pdf(3) == b"%PDF" and label.label_url  # retried on download


def test_emailing_sends_the_pdf_once_and_never_raises():
    mailer = FakeMailer()
    service, _ = _return_service(mailer=mailer)
    label = service.create(3)
    assert service.email(3) is True and mailer.sent == [("m@x.it", "RET-1", b"%PDF")] and label.emailed_at is not None
    broken, _ = _return_service(mailer=FakeMailer(fail=True))
    broken.create(3)
    assert broken.email(3) is False
    nobody, _ = _return_service(mailer=FakeMailer(), order=_return_order(shipping_email=None))
    nobody.create(3)
    assert nobody.email(3) is False


def test_the_email_attaches_the_label_and_escapes_the_name():
    from app.services.email.models import EmailAttachment, EmailMessage
    sent = []
    mailer = ReturnLabelMailer(sent.append, EmailMessage, EmailAttachment, "Shop")
    label = SendcloudReturnLabelORM(tracking_number="T1", tracking_url="https://t.example/T1")
    mailer.send("m@x.it", "<b>Mario", "RET-1", label, b"%PDF")
    mail = sent[0]
    assert mail.attachments[0].filename == "return-RET-1.pdf" and mail.attachments[0].content == b"%PDF"
    assert "&lt;b&gt;Mario" in mail.body_html and "https://t.example/T1" in mail.body_html
    unsafe = SendcloudReturnLabelORM(tracking_number="T1", tracking_url="javascript:alert(1)")
    assert "javascript" not in mailer.build("a@b.it", "x", "RET-2", unsafe, b"").body_html


def test_the_client_announces_a_return_on_api_v3_and_reads_v3_errors():
    seen = []

    def handler(request):
        seen.append((request.method, str(request.url)))
        if request.url.path.endswith("announce-synchronously"):
            return httpx.Response(400, json={"errors": [{"status": "400", "code": "invalid", "detail": "Invalid postal code."}]})
        return httpx.Response(200, json={"tracking_number": "T1"})

    client = SendcloudClient(CONFIG, transport=httpx.MockTransport(handler))
    with pytest.raises(SendcloudAPIError, match="Invalid postal code"):
        client.create_return({"x": 1})
    assert client.get_return(77) == {"tracking_number": "T1"}
    assert seen[0] == ("POST", "https://panel.sendcloud.sc/api/v3/returns/announce-synchronously")
    assert seen[1] == ("GET", "https://panel.sendcloud.sc/api/v3/returns/77")


def test_returns_need_the_whole_returns_address():
    assert RETURN_CONFIG.can_make_returns
    assert not SendcloudConfig(**{**RETURN_CONFIG.__dict__, "return_country": "ITA"}).can_make_returns
    assert not SendcloudConfig(**{**RETURN_CONFIG.__dict__, "return_option_code": ""}).can_make_returns
