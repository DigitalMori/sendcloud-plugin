"""HTTP adapter of the Sendcloud plugin, mounted under /api/v1/plugins/sendcloud."""

import json
import logging
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy.orm import Session

from app.core.collaborators import order_repository_for
from app.core.exceptions import BusinessRuleViolationError, DomainValidationError, EntityNotFoundError
from app.core.permissions import get_current_user, require_permission
from app.core.rate_limit import InMemoryRateLimiter
from app.db.session import get_db
from app.plugins.sendcloud.client import SendcloudClient
from app.plugins.sendcloud.config import SendcloudConfig
from app.plugins.sendcloud.models import SendcloudParcelORM, SendcloudReturnLabelORM
from app.plugins.sendcloud.return_label_mail import ReturnLabelMailer
from app.plugins.sendcloud.return_labels import LABEL_STATUSES, ReturnLabelService
from app.plugins.sendcloud.repository import SendcloudParcelRepository, SendcloudReturnLabelRepository
from app.plugins.sendcloud.service import ParcelService
from app.plugins.sendcloud.webhooks import SendcloudWebhookHandler
from app.repositories.settings import SettingsRepository
from app.routes.order import get_order_controller
from app.schemas.user import UserInternal

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/sendcloud", tags=["Plugin: Sendcloud"])

MANAGE_PERMISSION = "orders:manage"
MAX_WEBHOOK_BODY_BYTES = 256 * 1024
sendcloud_webhook_limiter = InMemoryRateLimiter(requests_limit=300, window_seconds=60, name="sendcloud_webhook")


def get_sendcloud_config(db: Session = Depends(get_db)) -> SendcloudConfig:
    store = SettingsRepository(db).get_settings(1)
    return SendcloudConfig.from_settings(getattr(store, "extra_settings", None) or {})


def get_sendcloud_client(config: SendcloudConfig = Depends(get_sendcloud_config)) -> SendcloudClient:
    return SendcloudClient(config)


def get_parcel_service(
    client: SendcloudClient = Depends(get_sendcloud_client),
    config: SendcloudConfig = Depends(get_sendcloud_config),
    db: Session = Depends(get_db),
    order_ctrl: Any = Depends(get_order_controller),
) -> ParcelService:
    return ParcelService(client, config, SendcloudParcelRepository(db), order_ctrl.get_by_id, orders=order_ctrl)


def get_return_label_service(
    client: SendcloudClient = Depends(get_sendcloud_client),
    config: SendcloudConfig = Depends(get_sendcloud_config),
    db: Session = Depends(get_db),
    order_ctrl: Any = Depends(get_order_controller),
) -> ReturnLabelService:
    import app.services.email as email_module
    from app.repositories.order_return import OrderReturnRepository
    from app.repositories.user import UserRepository
    from app.services.email.models import EmailAttachment, EmailMessage

    store = SettingsRepository(db).get_settings(1)
    users = UserRepository(db)

    def locale_of(order: Any) -> Optional[str]:
        user = users.get(order.user_id) if getattr(order, "user_id", None) else None
        return getattr(user, "language", None)

    mailer = ReturnLabelMailer(
        email_module.get_email_service(db=db).send, EmailMessage, EmailAttachment, getattr(store, "store_name", "") or "",
    )
    return ReturnLabelService(
        client, config, SendcloudReturnLabelRepository(db), OrderReturnRepository(db).get_with_lines, order_ctrl.get_by_id,
        mailer=mailer, locale_of=locale_of,
    )


def get_webhook_handler(
    client: SendcloudClient = Depends(get_sendcloud_client),
    service: ParcelService = Depends(get_parcel_service),
    db: Session = Depends(get_db),
    order_ctrl: Any = Depends(get_order_controller),
) -> SendcloudWebhookHandler:
    orders = order_repository_for(db)

    def order_status(order_id: int) -> Optional[str]:
        order = orders.get(order_id)
        return getattr(order, "status", None)

    return SendcloudWebhookHandler(client, SendcloudParcelRepository(db), service, orders=order_ctrl, order_status=order_status)


def _view(parcel: Optional[SendcloudParcelORM]) -> Dict[str, Any]:
    if parcel is None:
        return {"has_parcel": False}
    return {
        "has_parcel": True,
        "parcel_id": parcel.parcel_id,
        "carrier": parcel.carrier,
        "tracking_number": parcel.tracking_number,
        "tracking_url": parcel.tracking_url,
        "status": parcel.status_message,
        "has_label": bool(parcel.label_url),
    }


def _return_view(record: Any, label: Optional[SendcloudReturnLabelORM], can_make: bool) -> Dict[str, Any]:
    return {
        "return_id": record.id,
        "return_number": record.return_number,
        "status": record.status,
        "can_create": can_make and label is None and record.status in LABEL_STATUSES,
        "has_label": label is not None,
        "carrier": label.carrier if label else None,
        "tracking_number": label.tracking_number if label else None,
        "tracking_url": label.tracking_url if label else None,
        "has_pdf": bool(label and label.label_url),
        "emailed": bool(label and label.emailed_at),
    }


def _http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, EntityNotFoundError):
        return HTTPException(status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, BusinessRuleViolationError):
        return HTTPException(status.HTTP_409_CONFLICT, detail=str(exc))
    return HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))


@router.get("/orders/{order_id}/parcel", dependencies=[Depends(require_permission(MANAGE_PERMISSION))])
def order_parcel(order_id: int, service: ParcelService = Depends(get_parcel_service)) -> Dict[str, Any]:
    return _view(service.parcel_of(order_id))


@router.post("/orders/{order_id}/parcel", dependencies=[Depends(require_permission(MANAGE_PERMISSION))])
def create_label(
    order_id: int,
    service: ParcelService = Depends(get_parcel_service),
    current_user: UserInternal = Depends(get_current_user),
) -> Dict[str, Any]:
    try:
        return _view(service.create_label(order_id, current_user))
    except (EntityNotFoundError, BusinessRuleViolationError, DomainValidationError) as exc:
        raise _http_error(exc)


@router.get("/orders/{order_id}/label", dependencies=[Depends(require_permission(MANAGE_PERMISSION))])
def download_label(order_id: int, service: ParcelService = Depends(get_parcel_service)) -> Response:
    try:
        pdf = service.label_pdf(order_id)
    except (EntityNotFoundError, DomainValidationError) as exc:
        raise _http_error(exc)
    return Response(content=pdf, media_type="application/pdf", headers={"Cache-Control": "no-store"})


@router.delete("/orders/{order_id}/parcel", dependencies=[Depends(require_permission(MANAGE_PERMISSION))])
def cancel_parcel(order_id: int, service: ParcelService = Depends(get_parcel_service)) -> Dict[str, Any]:
    try:
        service.cancel(order_id)
    except (EntityNotFoundError, DomainValidationError) as exc:
        raise _http_error(exc)
    return {"has_parcel": False}


@router.get("/orders/{order_id}/returns", dependencies=[Depends(require_permission(MANAGE_PERMISSION))])
def order_returns(
    order_id: int, db: Session = Depends(get_db), config: SendcloudConfig = Depends(get_sendcloud_config),
) -> Dict[str, Any]:
    """The returns of an order with the state of their labels (the order panel of the back office)."""
    from app.repositories.order_return import OrderReturnRepository

    records = OrderReturnRepository(db).for_order(order_id)
    labels = SendcloudReturnLabelRepository(db).for_returns([r.id for r in records])
    return {"returns": [_return_view(r, labels.get(r.id), config.can_make_returns) for r in records]}


@router.post("/returns/{return_id}/label", dependencies=[Depends(require_permission(MANAGE_PERMISSION))])
def create_return_label(return_id: int, service: ReturnLabelService = Depends(get_return_label_service)) -> Dict[str, Any]:
    """Buy the return label and email it to the customer (a mail problem does not undo the label)."""
    try:
        label = service.create(return_id)
    except (EntityNotFoundError, BusinessRuleViolationError, DomainValidationError) as exc:
        raise _http_error(exc)
    emailed = bool(label.emailed_at) or service.email(return_id)
    return {"return_id": return_id, "has_label": True, "carrier": label.carrier, "tracking_number": label.tracking_number, "emailed": emailed}


@router.post("/returns/{return_id}/label/email", dependencies=[Depends(require_permission(MANAGE_PERMISSION))])
def email_return_label(return_id: int, service: ReturnLabelService = Depends(get_return_label_service)) -> Dict[str, Any]:
    return {"emailed": service.email(return_id)}


@router.get("/returns/{return_id}/label", dependencies=[Depends(require_permission(MANAGE_PERMISSION))])
def download_return_label(return_id: int, service: ReturnLabelService = Depends(get_return_label_service)) -> Response:
    try:
        pdf = service.pdf(return_id)
    except (EntityNotFoundError, DomainValidationError) as exc:
        raise _http_error(exc)
    return Response(content=pdf, media_type="application/pdf", headers={"Cache-Control": "no-store"})


@router.post("/webhook", summary="Receive Sendcloud parcel status notifications", dependencies=[Depends(sendcloud_webhook_limiter)])
async def webhook(request: Request, handler: SendcloudWebhookHandler = Depends(get_webhook_handler)) -> Dict[str, str]:
    body = await request.body()
    if len(body) > MAX_WEBHOOK_BODY_BYTES:
        raise HTTPException(413, detail="Payload too large.")
    try:
        payload = json.loads(body or b"{}")
    except ValueError:
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    outcome = handler.handle(body, request.headers.get("Sendcloud-Signature"), payload)
    if outcome == "invalid":
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="Invalid signature.")
    return {"status": outcome}
