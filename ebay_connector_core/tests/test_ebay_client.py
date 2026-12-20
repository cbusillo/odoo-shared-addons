import os
import threading
import urllib.error
import urllib.parse
import urllib.request
from base64 import b64decode
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import patch

from odoo.addons.ebay_connector_core.services import ebay_client
from odoo.addons.ebay_connector_core.services.ebay_client import (
    ENVIRONMENT_HOSTS,
    ORDER_IDS_PER_REQUEST,
    PRODUCTION,
    SELLER_CREDENTIAL_KEYS,
    SELLER_SCOPES,
    TOKEN_EXPIRY_MARGIN_SECONDS,
    TOKEN_PATH,
    EbayApiError,
    EbayConnectionError,
    EbayCredentialKeys,
    EbayCredentials,
    EbayOAuthClient,
    EbayReadClient,
    HttpAnswer,
)
from odoo.tests import BaseCase, tagged

from .fixtures.fake_ebay import FakeSend, answer, sent_form

CREDENTIALS = EbayCredentials(
    environment="sandbox",
    client_id="test-app-id",
    client_secret="test-cert-id",
    refresh_token="test-refresh-token",
)
TOKEN_TTL = 7200
TOKEN = answer(200, {"access_token": "test-access-token", "expires_in": TOKEN_TTL})
WINDOW = (datetime(2026, 11, 1), datetime(2026, 11, 15))


def _client(*answers: HttpAnswer) -> tuple[EbayReadClient, FakeSend]:
    send = FakeSend([TOKEN, *answers])
    return EbayReadClient(CREDENTIALS, send=send), send


def _query(url: str) -> dict[str, list[str]]:
    return urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)


@tagged("post_install", "-at_install")
class TestEbayReadClient(BaseCase):
    def test_every_request_after_the_token_exchange_is_a_read(self) -> None:
        client, send = _client(answer(200, {"transactions": [{"transactionId": "1"}], "total": 1}), answer(200, {"orders": []}))

        list(client.iter_transactions(*WINDOW))
        client.get_orders(["12-34567-89012"])

        token_request, *api_requests = send.requests
        self.assertTrue(token_request.full_url.endswith(TOKEN_PATH))
        self.assertEqual([request.get_method() for request in api_requests], ["GET", "GET"])
        self.assertFalse(any(request.data for request in api_requests))

    def test_token_exchange_sends_the_declared_seller_scopes(self) -> None:
        client, send = _client(answer(200, {"orders": []}))

        client.get_orders(["12-34567-89012"])

        self.assertEqual(sent_form(send.requests[0])["scope"][0].split(), list(SELLER_SCOPES))

    def test_sandbox_credentials_only_reach_sandbox_hosts(self) -> None:
        client, send = _client(answer(200, {"transactions": [], "total": 0}), answer(200, {"orders": []}))

        list(client.iter_transactions(*WINDOW))
        client.get_orders(["12-34567-89012"])

        self.assertEqual(len(send.requests), 3)
        for request in send.requests:
            self.assertTrue((urllib.parse.urlsplit(request.full_url).hostname or "").endswith(".sandbox.ebay.com"))

    def test_transactions_are_read_page_by_page_until_a_short_page(self) -> None:
        client, send = _client(
            answer(200, {"transactions": [{"transactionId": "1"}, {"transactionId": "2"}]}),
            answer(200, {"transactions": [{"transactionId": "3"}]}),
        )

        with patch.object(ebay_client, "TRANSACTION_PAGE_LIMIT", 2):
            transactions = list(client.iter_transactions(*WINDOW))

        self.assertEqual([transaction["transactionId"] for transaction in transactions], ["1", "2", "3"])
        self.assertEqual([_query(request.full_url)["offset"] for request in send.requests[1:]], [["0"], ["2"]])

    def test_order_ids_are_split_across_bounded_batches(self) -> None:
        order_ids = [f"12-00000-{number:05d}" for number in range(ORDER_IDS_PER_REQUEST + 1)]
        client, send = _client(
            answer(200, {"orders": [{"orderId": order_ids[0]}]}), answer(200, {"orders": [{"orderId": order_ids[-1]}]})
        )

        orders = client.get_orders(order_ids)

        self.assertEqual([order["orderId"] for order in orders], [order_ids[0], order_ids[-1]])
        self.assertEqual(_query(send.requests[2].full_url)["orderIds"], [order_ids[-1]])

    def test_redirect_is_refused_so_credentials_never_follow_it(self) -> None:
        paths_asked: list[str] = []

        class Redirecting(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                paths_asked.append(self.path)
                self.send_response(302)
                self.send_header("Location", "/elsewhere")
                self.end_headers()

            def log_message(self, format: str, *args: object) -> None:
                return None

        server = HTTPServer(("127.0.0.1", 0), Redirecting)
        serving = threading.Thread(target=server.serve_forever)
        serving.start()
        try:
            request = urllib.request.Request(f"http://127.0.0.1:{server.server_port}/first", headers={"Authorization": "Bearer x"})
            with (
                patch.object(urllib.request, "proxy_bypass", return_value=True),
                self.assertRaises(urllib.error.HTTPError) as refused,
            ):
                ebay_client._OPENER.open(request, timeout=1)
            with refused.exception as redirect:
                redirected = HttpAnswer(redirect.code, redirect.read())
        finally:
            server.shutdown()
            serving.join()
            server.server_close()

        self.assertEqual(redirected.status, 302)
        self.assertEqual(paths_asked, ["/first"])
        with self.assertRaises(EbayApiError):
            _client(redirected)[0].get_orders(["12-34567-89012"])

    def test_refused_read_reports_ebay_error_without_credentials(self) -> None:
        client, _send = _client(
            answer(403, {"error": CREDENTIALS.refresh_token, "errors": [{"errorId": 1100, "message": CREDENTIALS.client_secret}]})
        )

        with self.assertRaises(EbayApiError) as refused:
            client.get_orders(["12-34567-89012"])

        self.assertEqual(refused.exception.error_ids, ("1100",))
        for secret in (CREDENTIALS.client_secret, CREDENTIALS.refresh_token, "test-access-token"):
            self.assertNotIn(secret, str(refused.exception))
            self.assertNotIn(secret, repr(CREDENTIALS))

    def test_access_token_refreshes_at_the_expiry_margin(self) -> None:
        client, send = _client(answer(200, {}), answer(200, {}), TOKEN, answer(200, {}))

        with patch.object(ebay_client.time, "monotonic", return_value=0) as clock:
            client.get_orders(["first"])
            clock.return_value = TOKEN_TTL - TOKEN_EXPIRY_MARGIN_SECONDS - 1
            client.get_orders(["second"])
            clock.return_value += 1
            client.get_orders(["third"])

        self.assertEqual([request.get_method() for request in send.requests], ["POST", "GET", "GET", "POST", "GET"])

    def test_invalid_access_token_stops_before_the_api_call(self) -> None:
        send = FakeSend([answer(200, {"access_token": ""})])
        client = EbayReadClient(CREDENTIALS, send=send)

        with self.assertRaises(EbayApiError):
            client.get_orders(["order"])

        self.assertEqual([request.get_method() for request in send.requests], ["POST"])

    def test_plain_http_is_refused_before_opening_the_connection(self) -> None:
        with self.assertRaises(EbayConnectionError):
            ebay_client._send_over_https(urllib.request.Request("http://127.0.0.1/"))

    def test_production_connection_is_only_permitted_in_prod(self) -> None:
        keys = SELLER_CREDENTIAL_KEYS
        environment = {
            keys.environment: "production",
            keys.client_id: CREDENTIALS.client_id,
            keys.client_secret: CREDENTIALS.client_secret,
            keys.refresh_token: CREDENTIALS.refresh_token,
        }
        production_credentials = EbayCredentials(
            "production", CREDENTIALS.client_id, CREDENTIALS.client_secret, CREDENTIALS.refresh_token
        )
        send = FakeSend([TOKEN, answer(200, {})])
        with patch.dict(os.environ, environment, clear=True):
            self.assertIsNone(EbayReadClient.from_environment(send=send))
            with self.assertRaises(EbayConnectionError):
                EbayReadClient(production_credentials, send=send)
        self.assertFalse(send.requests)

        with patch.dict(os.environ, {**environment, "PLATFORM_INSTANCE": "prod"}, clear=True):
            client = EbayReadClient.from_environment(send=send)
            assert client is not None
            client.get_orders(["order"])
        expected_host = urllib.parse.urlsplit(ENVIRONMENT_HOSTS[PRODUCTION].api).netloc
        self.assertEqual(
            [urllib.parse.urlsplit(request.full_url).netloc for request in send.requests], [expected_host, expected_host]
        )

        with patch.dict(os.environ, {"PLATFORM_INSTANCE": "preview"}, clear=True), self.assertRaises(EbayConnectionError):
            client.get_orders(["order"])
        self.assertEqual(len(send.requests), 2)

    def test_incomplete_credentials_do_not_send_requests(self) -> None:
        keys = SELLER_CREDENTIAL_KEYS
        environment = {
            keys.environment: "sandbox",
            keys.client_id: CREDENTIALS.client_id,
            keys.client_secret: CREDENTIALS.client_secret,
            keys.refresh_token: CREDENTIALS.refresh_token,
        }
        send = FakeSend([])
        for key in environment:
            with self.subTest(key=key), patch.dict(os.environ, {**environment, key: " "}, clear=True):
                self.assertIsNone(EbayReadClient.from_environment(send=send))
        self.assertFalse(send.requests)

    def test_separate_purpose_does_not_fall_back_to_seller_credentials(self) -> None:
        class SeparatePurposeClient(EbayOAuthClient):
            _credential_keys = EbayCredentialKeys("OTHER_ENV", "OTHER_ID", "OTHER_SECRET", "OTHER_REFRESH")
            _scopes = ("test-purpose",)

        keys = SELLER_CREDENTIAL_KEYS
        environment = {
            keys.environment: "sandbox",
            keys.client_id: CREDENTIALS.client_id,
            keys.client_secret: CREDENTIALS.client_secret,
            keys.refresh_token: CREDENTIALS.refresh_token,
            "OTHER_ENV": "sandbox",
            "OTHER_ID": "other-app",
            "OTHER_SECRET": "other-secret",
        }
        send = FakeSend([TOKEN])
        with patch.dict(os.environ, environment, clear=True):
            self.assertIsNone(SeparatePurposeClient.from_environment(send=send))
            self.assertFalse(send.requests)

        with patch.dict(os.environ, {**environment, "OTHER_REFRESH": "other-refresh-token"}, clear=True):
            client = SeparatePurposeClient.from_environment(send=send)
            assert client is not None
            client._current_access_token()

        request = send.requests[0]
        authorization = request.get_header("Authorization")
        assert authorization is not None
        self.assertEqual(b64decode(authorization.removeprefix("Basic ")), b"other-app:other-secret")
        form = sent_form(request)
        self.assertEqual(form["refresh_token"], ["other-refresh-token"])
        self.assertEqual(form["scope"], ["test-purpose"])
