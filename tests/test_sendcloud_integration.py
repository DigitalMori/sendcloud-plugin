"""The plugin through the real application: routes exist, are guarded, and the webhook demands a signature."""

import json

from app.plugins.sendcloud.client import sign
from tests.conftest import client, customer_headers, db_session, registered_customer, setup_test_db  # noqa: F401


def test_order_routes_require_staff(client, customer_headers):
    assert client.get("/api/v1/plugins/sendcloud/orders/1/parcel").status_code in (401, 403)
    assert client.post("/api/v1/plugins/sendcloud/orders/1/parcel", headers=customer_headers).status_code == 403
    assert client.get("/api/v1/plugins/sendcloud/orders/1/label", headers=customer_headers).status_code == 403


def test_webhook_without_a_valid_signature_is_refused(client):
    body = json.dumps({"action": "parcel_status_changed", "parcel": {"id": 1}}).encode()
    assert client.post("/api/v1/plugins/sendcloud/webhook", content=body).status_code == 401
    forged = client.post("/api/v1/plugins/sendcloud/webhook", content=body, headers={"Sendcloud-Signature": sign(body, "guess")})
    assert forged.status_code == 401


def test_webhook_with_a_non_ascii_signature_is_refused_not_a_crash(client):
    body = b"{}"
    response = client.post("/api/v1/plugins/sendcloud/webhook", content=body, headers={"Sendcloud-Signature": "é".encode("utf-8")})
    assert response.status_code == 401


def test_oversized_webhook_is_refused(client):
    assert client.post("/api/v1/plugins/sendcloud/webhook", content=b"x" * (300 * 1024)).status_code in (401, 413)


def test_return_label_routes_require_staff(client, customer_headers):
    assert client.get("/api/v1/plugins/sendcloud/orders/1/returns").status_code in (401, 403)
    assert client.post("/api/v1/plugins/sendcloud/returns/1/label", headers=customer_headers).status_code == 403
    assert client.post("/api/v1/plugins/sendcloud/returns/1/label/email", headers=customer_headers).status_code == 403
    assert client.get("/api/v1/plugins/sendcloud/returns/1/label", headers=customer_headers).status_code == 403
