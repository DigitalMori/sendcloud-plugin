"""The email that brings the customer the prepaid return label (SRP: building and sending)."""

from html import escape
from typing import Any, Callable, Optional

from app.core.i18n import get_translator


class ReturnLabelMailer:
    def __init__(self, deliver: Callable[[Any], None], message_factory: Callable[..., Any], attachment_factory: Callable[..., Any], store_name: str):
        self._deliver, self._message, self._attachment = deliver, message_factory, attachment_factory
        self._store = store_name or "ZenShop"

    def build(self, to: str, name: str, return_number: str, label: Any, pdf: bytes, locale: Optional[str] = None) -> Any:
        t = get_translator(locale) if locale else (lambda text: text)
        greeting = t("Hi {name},").replace("{name}", escape(name or ""))
        intro = t("Here is the prepaid label for your return {number}. Print it, attach it to the parcel and hand it to the carrier.").replace("{number}", return_number)
        tracking = ""
        if label.tracking_number:
            tracking = f"{t('Tracking')}: {label.tracking_number}"
        url = label.tracking_url if str(label.tracking_url or "").lower().startswith("https://") else ""
        html = (
            f'<div style="font-family:Arial,sans-serif;max-width:560px;margin:auto;color:#0f172a">'
            f'<h2>{escape(self._store)}</h2><p>{greeting}</p><p>{escape(intro)}</p>'
            + (f"<p>{escape(tracking)}</p>" if tracking else "")
            + (f'<p><a href="{escape(url, quote=True)}">{escape(t("Track the parcel"))}</a></p>' if url else "")
            + "</div>"
        )
        text = "\n".join(filter(None, [t("Hi {name},").replace("{name}", name or ""), intro, tracking, url]))
        message = self._message(to=to, subject=t("Your return label"), body_text=text, body_html=html)
        message.attachments.append(self._attachment(filename=f"return-{return_number}.pdf", content=pdf, content_type="application/pdf"))
        return message

    def send(self, to: str, name: str, return_number: str, label: Any, pdf: bytes, locale: Optional[str] = None) -> None:
        self._deliver(self.build(to, name, return_number, label, pdf, locale))
