"""Plugin configuration read from the store ``extra_settings`` (SRP: parsing only, no I/O)."""

from dataclasses import dataclass
from typing import Any, Mapping

from app.core.security import decrypt_field

PUBLIC_KEY_KEY = "sendcloud_api_key"          # "api_key" in the name: stored encrypted
SECRET_KEY_KEY = "sendcloud_api_secret"       # "secret" in the name: stored encrypted
SHIPPING_METHOD_KEY = "sendcloud_shipping_method_id"
SENDER_ADDRESS_KEY = "sendcloud_sender_address_id"
USE_RATES_KEY = "sendcloud_use_rates"


def _positive_int(value: Any) -> int:
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return 0
    return number if number > 0 else 0


@dataclass(frozen=True)
class SendcloudConfig:
    public_key: str = ""
    secret_key: str = ""
    shipping_method_id: int = 0   # the Sendcloud shipping method (carrier + service) labels are bought with
    sender_address_id: int = 0    # optional: which Sendcloud sender address ships from
    use_rates: bool = False       # price the courier fee at checkout with the method's Sendcloud rate

    @property
    def configured(self) -> bool:
        return bool(self.public_key and self.secret_key)

    @property
    def can_buy_labels(self) -> bool:
        return self.configured and self.shipping_method_id > 0

    @property
    def can_quote_rates(self) -> bool:
        return self.use_rates and self.can_buy_labels

    @classmethod
    def from_settings(cls, extra: Mapping[str, Any]) -> "SendcloudConfig":
        return cls(
            public_key=(decrypt_field(extra.get(PUBLIC_KEY_KEY, "")) or "").strip(),
            secret_key=(decrypt_field(extra.get(SECRET_KEY_KEY, "")) or "").strip(),
            shipping_method_id=_positive_int(extra.get(SHIPPING_METHOD_KEY)),
            sender_address_id=_positive_int(extra.get(SENDER_ADDRESS_KEY)),
            use_rates=extra.get(USE_RATES_KEY) in (True, "true", "True", "1", 1),
        )
