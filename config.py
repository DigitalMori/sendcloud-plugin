"""Plugin configuration read from the store ``extra_settings`` (SRP: parsing only, no I/O)."""

from dataclasses import dataclass
from typing import Any, Mapping

from app.core.security import decrypt_field

PUBLIC_KEY_KEY = "sendcloud_api_key"          # "api_key" in the name: stored encrypted
SECRET_KEY_KEY = "sendcloud_api_secret"       # "secret" in the name: stored encrypted
SHIPPING_METHOD_KEY = "sendcloud_shipping_method_id"
SENDER_ADDRESS_KEY = "sendcloud_sender_address_id"
USE_RATES_KEY = "sendcloud_use_rates"
RETURN_OPTION_KEY = "sendcloud_return_option_code"
RETURN_NAME_KEY = "sendcloud_return_name"
RETURN_ADDRESS_KEY = "sendcloud_return_address"
RETURN_POSTAL_CODE_KEY = "sendcloud_return_postal_code"
RETURN_CITY_KEY = "sendcloud_return_city"
RETURN_COUNTRY_KEY = "sendcloud_return_country"


def _positive_int(value: Any) -> int:
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return 0
    return number if number > 0 else 0


def _text(value: Any) -> str:
    return " ".join(str(value or "").split())


@dataclass(frozen=True)
class SendcloudConfig:
    public_key: str = ""
    secret_key: str = ""
    shipping_method_id: int = 0   # the Sendcloud shipping method (carrier + service) labels are bought with
    sender_address_id: int = 0    # optional: which Sendcloud sender address ships from
    return_option_code: str = ""  # Sendcloud shipping option used for return labels, e.g. "dpd:return/return"
    return_name: str = ""         # where returns are sent: the store's returns address
    return_address: str = ""
    return_postal_code: str = ""
    return_city: str = ""
    return_country: str = ""
    use_rates: bool = False       # price the courier fee at checkout with the method's Sendcloud rate

    @property
    def configured(self) -> bool:
        return bool(self.public_key and self.secret_key)

    @property
    def can_buy_labels(self) -> bool:
        return self.configured and self.shipping_method_id > 0

    @property
    def can_make_returns(self) -> bool:
        return bool(
            self.configured and self.return_option_code and self.return_name and self.return_address
            and self.return_postal_code and self.return_city and len(self.return_country) == 2
        )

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
            return_option_code=_text(extra.get(RETURN_OPTION_KEY)),
            return_name=_text(extra.get(RETURN_NAME_KEY)),
            return_address=_text(extra.get(RETURN_ADDRESS_KEY)),
            return_postal_code=_text(extra.get(RETURN_POSTAL_CODE_KEY)),
            return_city=_text(extra.get(RETURN_CITY_KEY)),
            return_country=_text(extra.get(RETURN_COUNTRY_KEY)).upper(),
            use_rates=extra.get(USE_RATES_KEY) in (True, "true", "True", "1", 1),
        )
