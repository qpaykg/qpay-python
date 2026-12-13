import json
import re
from datetime import datetime
from typing import Any, cast

from ._types import Checkout, QPayError, invalid_response

_ORDER_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,119}")
_AMOUNT = re.compile(r"(0|[1-9][0-9]{0,11})(?:\.([0-9]{1,2}))?")
_CHECKOUT_PATH = re.compile(r"/c/[A-Za-z0-9_-]+", re.ASCII)
_UTC = re.compile(
    r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.(\d+))?(?:Z|\+00:00)", re.ASCII
)
_FIELDS = {
    "orderId", "description", "amount", "currency", "mode", "status",
    "checkoutUrl", "expiresAt", "receipt", "delivery",
}


def validate_order_id(order_id: str) -> None:
    if not isinstance(order_id, str) or not _ORDER_ID.fullmatch(order_id):
        raise QPayError("validation", "Invalid order_id")


def _normalize_amount(amount: str) -> str | None:
    if not isinstance(amount, str) or not (match := _AMOUNT.fullmatch(amount)):
        return None
    fraction = (match[2] or "").ljust(2, "0")
    normalized = f"{match[1]}.{fraction}"
    return None if normalized == "0.00" else normalized


def _nonblank(value: str) -> bool:
    return (isinstance(value, str) and bool(value.strip())
            and not re.search(r"[\ud800-\udfff]", value))


def _valid_description(value: str) -> bool:
    return _nonblank(value) and len(value) <= 500


def create_terms(amount: str, description: str) -> dict[str, str]:
    normalized = _normalize_amount(amount)
    if not normalized:
        raise QPayError("validation", "Invalid amount")
    if not _valid_description(description):
        raise QPayError("validation", "Invalid description")
    return {"amount": normalized, "description": description}


def _utc_time(value: str) -> tuple[str, str] | None:
    if not isinstance(value, str) or not (parts := _UTC.fullmatch(value)):
        return None
    try:
        datetime.fromisoformat(parts[1])  # Validate the calendar and clock.
    except ValueError:
        return None
    # Keep all fractional digits, including precision beyond microseconds.
    return parts[1], (parts[2] or "").rstrip("0")


def _valid_checkout(data: Any, order_id: str, terms: dict[str, str] | None, origin: str) -> bool:
    if not isinstance(data, dict) or data.keys() != _FIELDS:
        return False
    if (data["orderId"] != order_id or data["currency"] != "KGS"
            or data["mode"] != "test" or data["delivery"] is not None
            or not _valid_description(data["description"])
            or not isinstance(data["amount"], str)
            or _normalize_amount(data["amount"]) != data["amount"]
            or not isinstance(data["checkoutUrl"], str)
            or not data["checkoutUrl"].startswith(origin)
            or not _CHECKOUT_PATH.fullmatch(data["checkoutUrl"][len(origin):])):
        return False
    if terms and any(data[key] != value for key, value in terms.items()):
        return False
    expires = _utc_time(data["expiresAt"])
    if expires is None:
        return False
    receipt = data["receipt"]
    if data["status"] in ("pending", "expired"):
        return receipt is None
    if (data["status"] != "confirmed" or not isinstance(receipt, dict)
            or receipt.keys() != {"id", "confirmedAt"} or not _nonblank(receipt["id"])):
        return False
    confirmed = _utc_time(receipt["confirmedAt"])
    return confirmed is not None and confirmed < expires


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("Duplicate JSON field")
    return data


def parse_response(
    body: bytes, status: int, order_id: str, terms: dict[str, str] | None, origin: str
) -> Checkout:
    try:
        data = json.loads(body.decode("utf-8"), object_pairs_hook=_unique)
    except (ValueError, RecursionError):
        raise invalid_response(status) from None
    if status != 200:
        if (not isinstance(data, dict) or data.keys() != {"error"}
                or not _nonblank(data["error"])):
            raise invalid_response(status)
        raise QPayError("http", f"QPay HTTP {status}", status)
    if not _valid_checkout(data, order_id, terms, origin):
        raise invalid_response(status)
    return cast(Checkout, data)
