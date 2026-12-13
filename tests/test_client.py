import json
import os
import threading
import time
import unittest
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from qpaykg import QPayClient, QPayError

KEY = "local-fixture-only"
ORDER = "A.9_x-0"
DESCRIPTION = '  Сабак: "Тест" 🌐  '
TERMS = {"amount": "125.50", "description": DESCRIPTION}
PENDING = {
    "orderId": ORDER, **TERMS, "currency": "KGS", "mode": "test", "status": "pending",
    "delivery": None, "checkoutUrl": "https://builder.qpay.kg/c/fake_token-1",
    "expiresAt": "2028-02-29T12:30:00.000Z", "receipt": None,
}
RECEIPT = {"id": "test-r1", "confirmedAt": "2028-02-29T12:05:00+00:00"}
CONFIRMED = {**PENDING, "status": "confirmed", "receipt": RECEIPT}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        self.server.calls.append((self.command, self.path, self.headers, self.body))
        self.server.handle_call(self)

    do_PUT = do_GET

    def reply(self, data, status=200, content_type="application/json; charset=utf-8", **headers):
        if not isinstance(data, bytes):
            data = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        for key, value in headers.items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(data)


class ClientTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.url = f"http://127.0.0.1:{cls.server.server_port}"
        PENDING["checkoutUrl"] = cls.url + "/c/fake_token-1"
        CONFIRMED["checkoutUrl"] = PENDING["checkoutUrl"]
        cls.thread = threading.Thread(target=cls.server.serve_forever, args=(0.03,), daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    def setUp(self):
        self.server.calls = []
        self.server.handle_call = lambda h: h.reply(PENDING)
        self.client = QPayClient(KEY, base_url=self.url)

    @contextmanager
    def failure(self, kind, status=None):
        with self.assertRaises(QPayError) as caught:
            yield
        error = caught.exception
        self.assertEqual((error.kind, error.status), (kind, status))
        for secret in (KEY, PENDING["checkoutUrl"]):
            self.assertNotIn(secret, repr(error))
            self.assertNotIn(secret, str(error))

    def test_env_wire_format_and_no_cookie(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.failure("validation"):
                QPayClient()
            os.environ.update(QPAY_BASE_URL=self.url + "/", QPAY_API_KEY=KEY)
            client = QPayClient()
        self.assertNotIn(KEY, repr(client))
        self.server.handle_call = lambda h: h.reply(
            PENDING if h.command == "PUT" else CONFIRMED, **{"Set-Cookie": "bad=1"}
        )
        created = client.create_checkout(order_id=ORDER, amount="125.5", description=DESCRIPTION)
        self.assertEqual(created, PENDING)
        self.assertEqual(client.get_checkout(ORDER), CONFIRMED)
        put, get = self.server.calls
        self.assertEqual([put[0], get[0]], ["PUT", "GET"])
        for _, path, headers, _ in (put, get):
            self.assertEqual(path, f"/v1/orders/{ORDER}/checkout")
            self.assertEqual(headers["Authorization"], f"Bearer {KEY}")
            self.assertNotIn("Cookie", headers)
        self.assertEqual(put[2]["Content-Type"], "application/json")
        self.assertEqual(json.loads(put[3]), TERMS)
        self.assertNotIn("Content-Type", get[2])
        self.assertEqual(get[3], b"")

    def test_lost_reply_repeat_conflict_and_expiry(self):
        saved = None

        def commit(h):
            nonlocal saved
            if saved is None:
                saved = h.body  # Commit before the connection drops without a reply.
                h.close_connection = True
            elif saved != h.body:
                h.reply({"error": "conflict"}, 409)
            else:
                h.reply(CONFIRMED)

        self.server.handle_call = commit
        put = self.client.create_checkout
        with self.failure("network"):
            put(ORDER, "125.5", DESCRIPTION)
        self.assertEqual(len(self.server.calls), 1)
        self.assertEqual(put(ORDER, **TERMS), CONFIRMED)
        self.assertEqual(put(ORDER, **TERMS)["receipt"], RECEIPT)
        with self.failure("http", 409):
            put(ORDER, "126", DESCRIPTION)
        with self.failure("http", 409):
            put(ORDER, "125.50", "другое")
        self.server.handle_call = lambda h: h.reply({**PENDING, "status": "expired"})
        self.assertEqual(put(ORDER, **TERMS)["status"], "expired")

    def test_amount_and_unicode_boundaries(self):
        order_id = "0" + "a" * 119
        description = "🧪" * 500
        self.server.handle_call = lambda h: h.reply(
            {**PENDING, "orderId": order_id, **json.loads(h.body)}
        )
        for amount, expected in [("1", "1.00"), ("0.1", "0.10"), ("0.01", "0.01"),
                                 ("999999999999.99", "999999999999.99")]:
            data = self.client.create_checkout(order_id, amount, description)
            self.assertEqual(data["amount"], expected)
            self.assertEqual(data["description"], description)

    def test_validation_before_io(self):
        for order_id in ("", None, 1, "_id", ".", "..", "a/b", "a?b", "a#b", "a%20b", "a\n",
                         "a b", "заказ", "a" * 121):
            with self.failure("validation"):
                self.client.get_checkout(order_id)
            with self.failure("validation"):
                self.client.create_checkout(order_id, **TERMS)
        for amount in (1, 1.2, True, None, "", "0", "0.0", "0.00", "01", ".1", "-1", "1.",
                       "00.1", "+1", "1e3", "1.234", "1,2", " 1", "1\n", "1000000000000", "१"):
            with self.failure("validation"):
                self.client.create_checkout(ORDER, amount, DESCRIPTION)
        for description in ("", None, "  ", "\ud800", 123, "🧪" * 501):
            with self.failure("validation"):
                self.client.create_checkout(ORDER, "1", description)
        self.assertFalse(self.server.calls)

    def test_origin_key_and_timeout(self):
        for url in ("http://localhost:8000", "http://[::1]:1234/", "https://127.0.0.1",
                    "https://builder.qpay.kg/", "https://builder.qpay.kg:443"):
            QPayClient(KEY, base_url=url)
        for url in ("", 1, "ftp://localhost", "http://builder.qpay.kg",
                    "https://builder.qpay.kg.evil", "https://builder.qpay.kg@localhost",
                    "https://other.test", "https://builder.qpay.kg:444",
                    "https://user:pwd@builder.qpay.kg", "http://0.0.0.0", "http://127.1",
                    "http://127.0.0.999", "http://127.0.0.1.evil", "http://127.0.0.1:65536",
                    "http://localhost:0", "http://localhost/.", "http://localhost?x",
                    "http://localhost#", "http://localhost\n", "http://localhost\\@evil",
                    "http://localhost/%2e%2e/"):
            with self.failure("validation"):
                QPayClient(KEY, base_url=url)
        for key in ("", " ", "a b", "a\r\nX: y", 1):
            with self.failure("validation"):
                QPayClient(key, base_url=self.url)
        for timeout in (0, -1, True, float("inf"), float("nan"), 2**31, "1"):
            with self.failure("validation"):
                QPayClient(KEY, base_url=self.url, timeout=timeout)

    def test_errors_and_broken_responses(self):
        for code in (400, 401, 404, 409, 429, 500):
            self.server.handle_call = lambda h: h.reply({"error": KEY + PENDING["checkoutUrl"]}, code)
            with self.failure("http", code):
                self.client.get_checkout(ORDER)
        for code, data in [
            (200, {"error": "failure"}), (200, {**PENDING, "error": "failure"}), (200, None),
            (200, []), (200, b"{"), (200, b"\xff"), (200, b" " * 65536 + b"{}"),
            (201, PENDING), (204, b""), (401, {}), (429, {"error": 1}), (500, PENDING),
            (502, b"<html>"), (200, b'{"orderId":"other",' + json.dumps(PENDING).encode()[1:]),
            (200, json.dumps(CONFIRMED).replace('"id":', '"id":"other","id":').encode()),
        ]:
            self.server.handle_call = lambda h: h.reply(data, code)
            with self.failure("protocol", code):
                self.client.get_checkout(ORDER)
        self.server.handle_call = lambda h: h.reply(PENDING, content_type="text/html")
        with self.failure("protocol", 200):
            self.client.get_checkout(ORDER)

    def test_redirects_are_not_followed(self):
        for code in (301, 302, 303, 307, 308):
            self.server.handle_call = lambda h: h.reply(PENDING, code, Location=self.url + "/trap")
            with self.failure("protocol", code):
                self.client.create_checkout(ORDER, **TERMS)
        self.assertEqual(len(self.server.calls), 5)

    def test_order_terms_status_dates_and_receipt(self):
        for field in PENDING:
            data = PENDING.copy()
            del data[field]
            self.server.handle_call = lambda h: h.reply(data)
            with self.failure("protocol", 200):
                self.client.get_checkout(ORDER)
        changes = [
            {**CONFIRMED, "orderId": "other"}, {"amount": 125.5}, {"amount": "125.5"},
            {"amount": "0.00"}, {"description": " "}, {"description": "x" * 501},
            {"currency": "USD"}, {"mode": "live"}, {"status": "paid"}, {"delivery": {}},
            {"expiresAt": "2027-02-29T12:00:00Z"}, {"expiresAt": "2028-02-29T12:00:00+06:00"},
            {"expiresAt": "2028-02-29T24:00:00Z"}, {"receipt": RECEIPT},
            {"status": "expired", "receipt": RECEIPT}, {"status": "confirmed"},
            {"status": "confirmed", "receipt": []},
        ]
        for change in [{"id": ""}, {"id": 1}, {"confirmedAt": "today"},
                       {"confirmedAt": PENDING["expiresAt"]}, {"confirmedAt": "2028-02-29T12:40:00Z"},
                       {"extra": True}]:
            changes.append({"status": "confirmed", "receipt": {**RECEIPT, **change}})
        for change in changes:
            self.server.handle_call = lambda h: h.reply({**PENDING, **change})
            with self.failure("protocol", 200):
                self.client.get_checkout(ORDER)
        for change in [{"amount": "125.51"}, {"description": DESCRIPTION.strip()}, {"orderId": "other"}]:
            self.server.handle_call = lambda h: h.reply({**CONFIRMED, **change})
            with self.failure("protocol", 200):
                self.client.create_checkout(ORDER, **TERMS)

    def test_invalid_checkout_urls(self):
        self.assertEqual(self.client.get_checkout(ORDER)["checkoutUrl"], self.url + "/c/fake_token-1")
        other_port = 1 if self.server.server_port != 1 else 2
        urls = [None, "/c/test", "https://builder.qpay.kg/c/test",
                f"http://127.0.0.1:{other_port}/c/test",
                self.url.replace("http:", "https:") + "/c/test",
                "https://user@builder.qpay.kg/c/test", "https://builder.qpay.kg@evil.test/c/test"]
        urls += [self.url + path for path in (
            "/c/", "/x/test", "/c/.", "/x/../c/test", "/c/a/b", "/c/a%2fb", "/c/a?x", "/c/a#x",
            "/c/test\n", "/c/a\\b",
        )]
        for url in urls:
            self.server.handle_call = lambda h: h.reply({**PENDING, "checkoutUrl": url})
            with self.failure("protocol", 200):
                self.client.get_checkout(ORDER)

    def test_timeout_before_headers_and_while_receiving(self):
        client = QPayClient(KEY, base_url=self.url, timeout=0.15)
        self.server.handle_call = lambda h: time.sleep(0.5)
        with self.failure("timeout"):
            client.get_checkout(ORDER)

        def trickle(h):
            h.send_response(200)
            h.send_header("Content-Type", "application/json")
            h.end_headers()
            try:
                for _ in range(80):
                    h.wfile.write(b" ")
                    time.sleep(0.015)
            except OSError:
                pass

        self.server.handle_call = trickle
        start = time.monotonic()
        with self.failure("timeout", 200):
            client.get_checkout(ORDER)
        self.assertLess(time.monotonic() - start, 1)
