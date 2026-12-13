from typing import Literal, TypedDict


class Receipt(TypedDict):
    id: str
    confirmedAt: str


class _CheckoutFields(TypedDict):
    orderId: str
    description: str
    amount: str
    currency: Literal["KGS"]
    mode: Literal["test"]
    checkoutUrl: str
    expiresAt: str
    delivery: None


class ConfirmedCheckout(_CheckoutFields):
    status: Literal["confirmed"]
    receipt: Receipt


class UnconfirmedCheckout(_CheckoutFields):
    status: Literal["pending", "expired"]
    receipt: None


Checkout = ConfirmedCheckout | UnconfirmedCheckout
QPayErrorKind = Literal["validation", "network", "timeout", "http", "protocol"]


class QPayError(Exception):
    """No request headers, transport details or raw API messages in exceptions."""

    def __init__(self, kind: QPayErrorKind, message: str, status: int | None = None):
        super().__init__(message)
        self.kind = kind
        self.status = status


def invalid_response(status: int) -> QPayError:
    return QPayError("protocol", "Invalid QPay response", status)
