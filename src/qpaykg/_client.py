import http.client
import json
import os
import re
import socket
from contextlib import closing, suppress
from threading import Timer
from time import monotonic
from urllib.parse import urlsplit

from ._contract import create_terms, parse_response, validate_order_id
from ._types import Checkout, QPayError, invalid_response

_ORIGIN = "https://builder.qpay.kg"
_LOCAL = re.compile(
    r"https?://(?:localhost|127(?:\.(?:0|[1-9][0-9]{0,2})){3}|\[::1\])"
    r"(?::[1-9][0-9]{0,4})?/?"
)
_JSON_TYPE = re.compile(r'application/json(?:\s*;\s*charset\s*=\s*(?:utf-8|"utf-8"))?', re.I | re.ASCII)
_MAX_BYTES = 64 * 1024


def _origin(value: str) -> tuple[str, str, int | None]:
    # Validate the original string, before urlsplit can remove control characters.
    if isinstance(value, str):
        if re.fullmatch(r"https://builder\.qpay\.kg(?::443)?/?", value):
            return "https", "builder.qpay.kg", 443
        if _LOCAL.fullmatch(value):
            parts = urlsplit(value)
            host = parts.hostname or ""
            try:
                if host.startswith("127."):
                    socket.inet_pton(socket.AF_INET, host)
                return parts.scheme, host, parts.port
            except (ValueError, OSError):
                pass
    raise QPayError("validation", "Invalid base_url")


def _abort(sock: socket.socket) -> None:
    with suppress(OSError):
        sock.shutdown(socket.SHUT_RDWR)


def _read(response: http.client.HTTPResponse) -> bytes:
    status = response.status
    if status != 200 and not 400 <= status <= 599:
        raise invalid_response(status)
    if not _JSON_TYPE.fullmatch(response.getheader("Content-Type", "")):
        raise invalid_response(status)
    length = response.getheader("Content-Length")
    if length is not None:
        if not re.fullmatch(r"[0-9]{1,15}", length) or int(length) > _MAX_BYTES or response.chunked:
            raise invalid_response(status)
    body = response.read(_MAX_BYTES + 1)
    if len(body) > _MAX_BYTES:
        raise invalid_response(status)
    if length is not None and len(body) != int(length):
        raise QPayError("network", "Incomplete QPay response", status)
    return body


class QPayClient:
    """Synchronous client. The timeout is in seconds; each call uses one connection."""

    __slots__ = ("_key", "_scheme", "_host", "_port", "_origin", "_timeout")

    def __init__(
        self, api_key: str | None = None, *, base_url: str | None = None, timeout: float = 10
    ) -> None:
        if api_key is None:
            api_key = os.environ.get("QPAY_API_KEY")
        if base_url is None:
            base_url = os.environ.get("QPAY_BASE_URL", _ORIGIN)
        if not isinstance(api_key, str) or not re.fullmatch(r"[\x21-\x7e]+", api_key):
            raise QPayError("validation", "Missing or invalid QPAY_API_KEY")
        if (isinstance(timeout, bool) or not isinstance(timeout, (float, int))
                or not 0 < timeout <= 2_147_483):
            raise QPayError("validation", "Invalid timeout")
        self._scheme, self._host, self._port = _origin(base_url)
        host = f"[{self._host}]" if ":" in self._host else self._host
        default_port = 443 if self._scheme == "https" else 80
        port = f":{self._port}" if self._port is not None and self._port != default_port else ""
        self._origin = f"{self._scheme}://{host}{port}"
        self._key = api_key
        self._timeout = timeout

    def create_checkout(self, order_id: str, amount: str, description: str) -> Checkout:
        """Create a test checkout or retrieve the same order under identical terms."""
        validate_order_id(order_id)
        return self._send(order_id, create_terms(amount, description))

    def get_checkout(self, order_id: str) -> Checkout:
        """Read a test checkout without changing its state."""
        validate_order_id(order_id)
        return self._send(order_id, None)

    def _send(self, order_id: str, terms: dict[str, str] | None) -> Checkout:
        path = f"/v1/orders/{order_id}/checkout"
        headers = {"Authorization": f"Bearer {self._key}", "Accept": "application/json"}
        body = None
        if terms is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(terms, ensure_ascii=False).encode("utf-8")
        # http.client does not follow redirects, use cookie jars or read proxy settings.
        transport = http.client.HTTPSConnection if self._scheme == "https" else http.client.HTTPConnection
        connection = transport(self._host, self._port, timeout=self._timeout)
        status = None
        deadline = monotonic() + self._timeout
        try:
            with closing(connection):
                connection.connect()
                remaining = deadline - monotonic()
                if remaining <= 0:
                    raise TimeoutError
                # A socket timeout alone resets on every byte of a trickled response.
                timer = Timer(remaining, _abort, args=(connection.sock,))
                timer.daemon = True
                timer.start()
                try:
                    connection.request("PUT" if terms else "GET", path, body, headers)
                    with connection.getresponse() as response:
                        status = response.status
                        raw = _read(response)
                        if monotonic() >= deadline:
                            raise TimeoutError
                finally:
                    timer.cancel()
        except (OSError, http.client.HTTPException, ValueError, QPayError) as exc:
            if isinstance(exc, TimeoutError) or monotonic() >= deadline:
                raise QPayError("timeout", "QPay timeout", status) from None
            if isinstance(exc, QPayError):
                raise
            raise QPayError("network", "QPay request failed", status) from None
        return parse_response(raw, response.status, order_id, terms, self._origin)
