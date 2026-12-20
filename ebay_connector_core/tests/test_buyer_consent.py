import json
import os
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit

from odoo.addons.ebay_connector_core.services.buyer_connection import BUYER_CALLBACK_PATH, BUYER_GRANT_PARAMETER, buyer_client
from odoo.addons.ebay_connector_core.services.ebay_buyer import BUYER_SCOPES
from odoo.addons.ebay_connector_core.services.ebay_client import EbayReadClient
from odoo.addons.ebay_connector_core.tests.fixtures.fake_ebay import FakeSend, answer, sent_form
from odoo.tests import HttpCase, TransactionCase, tagged

BUYER_ENV = {
    "PLATFORM_INSTANCE": "prod",
    "EBAY_BUYER_CLIENT_ID": "buyer-app-fixture",
    "EBAY_BUYER_CLIENT_SECRET": "buyer-secret-fixture",
    "EBAY_BUYER_RUNAME": "buyer-runame-fixture",
}


class TestBuyerConnection(TransactionCase):
    def test_seller_environment_cannot_supply_buyer_connection(self) -> None:
        self.env["ir.config_parameter"].sudo().set_str(
            BUYER_GRANT_PARAMETER,
            json.dumps({"client_id": "seller-app-fixture", "refresh_token": "buyer-refresh-fixture"}),
        )
        with patch.dict(
            os.environ,
            {
                "PLATFORM_INSTANCE": "prod",
                "EBAY_ENVIRONMENT": "production",
                "EBAY_CLIENT_ID": "seller-app-fixture",
                "EBAY_CLIENT_SECRET": "seller-secret-fixture",
                "EBAY_REFRESH_TOKEN": "seller-refresh-fixture",
                "EBAY_BUYER_RUNAME": BUYER_ENV["EBAY_BUYER_RUNAME"],
            },
            clear=True,
        ):
            self.assertIsNotNone(EbayReadClient.from_environment())
            self.assertIsNone(buyer_client(self.env))

    def test_copied_grant_cannot_connect_on_neutralized_database(self) -> None:
        parameters = self.env["ir.config_parameter"].sudo()
        parameters.set_str(
            BUYER_GRANT_PARAMETER,
            json.dumps({"client_id": BUYER_ENV["EBAY_BUYER_CLIENT_ID"], "refresh_token": "buyer-refresh-fixture"}),
        )
        parameters.set_str("database.is_neutralized", "true")
        with patch.dict(os.environ, BUYER_ENV):
            self.assertIsNone(buyer_client(self.env))


@tagged("post_install", "-at_install")
class TestBuyerConsent(HttpCase):
    def test_callback_without_settings_session_does_not_forward_code_to_login(self) -> None:
        response = self.url_open(f"{BUYER_CALLBACK_PATH}?code=fixture-code", allow_redirects=False)
        self.assertEqual(response.status_code, 403)
        self.assertNotIn("Location", response.headers)
        self.assertNotIn("fixture-code", response.text)

    def test_callback_binds_state_and_saves_only_the_buyer_grant(self) -> None:
        self.authenticate("admin", "admin")
        settings = self.env["res.config.settings"].create({})
        fake_send = FakeSend([answer(200, {"access_token": "temporary-access-fixture", "refresh_token": "buyer-refresh-fixture"})])
        parameters = self.env["ir.config_parameter"].sudo()
        with (
            patch.dict(os.environ, BUYER_ENV),
            patch("odoo.addons.ebay_connector_core.services.ebay_client._send_over_https", fake_send),
        ):
            self.assertFalse(settings.ebay_buyer_connected)
            consent = self._start_consent(settings.id)
            self.assertEqual(consent["scope"], [" ".join(BUYER_SCOPES)])
            self.assertEqual(consent["redirect_uri"], [BUYER_ENV["EBAY_BUYER_RUNAME"]])
            self.assertEqual(consent["response_type"], ["code"])

            invalid = self.url_open(f"{BUYER_CALLBACK_PATH}?state=invalid&code=this-must-not-be-exchanged", allow_redirects=False)
            self.assertEqual(invalid.status_code, 400)
            self.assertEqual(fake_send.requests, [])
            self.assertFalse(parameters.get_str(BUYER_GRANT_PARAMETER))

            callback_query = urlencode({"state": consent["state"][0], "code": "opaque-code+/=fixture"})
            callback_url = f"{BUYER_CALLBACK_PATH}?{callback_query}"
            success = self.url_open(callback_url, allow_redirects=False)
            self.assertEqual(success.status_code, 303)
            self.assertEqual(success.headers["Referrer-Policy"], "no-referrer")
            self.assertEqual(
                sent_form(fake_send.requests[0]),
                {
                    "grant_type": ["authorization_code"],
                    "code": ["opaque-code+/=fixture"],
                    "redirect_uri": [BUYER_ENV["EBAY_BUYER_RUNAME"]],
                },
            )
            replay = self.url_open(callback_url, allow_redirects=False)
            self.assertEqual(replay.status_code, 400)
            self.assertEqual(len(fake_send.requests), 1)
            grant = json.loads(parameters.get_str(BUYER_GRANT_PARAMETER))
            self.assertEqual(grant, {"client_id": BUYER_ENV["EBAY_BUYER_CLIENT_ID"], "refresh_token": "buyer-refresh-fixture"})
            self.assertIsNotNone(buyer_client(self.env))
            self.assertTrue(self.env["res.config.settings"].create({}).ebay_buyer_connected)

    def test_rejected_exchange_consumes_state_without_storing_or_echoing_the_code(self) -> None:
        self.authenticate("admin", "admin")
        settings = self.env["res.config.settings"].create({})
        fake_send = FakeSend([answer(400, {"error": "invalid_grant", "error_description": "private fixture"})])
        with (
            patch.dict(os.environ, BUYER_ENV),
            patch("odoo.addons.ebay_connector_core.services.ebay_client._send_over_https", fake_send),
        ):
            consent = self._start_consent(settings.id)
            query = urlencode({"state": consent["state"][0], "code": "rejected-fixture-code"})
            callback_url = f"{BUYER_CALLBACK_PATH}?{query}"
            rejected = self.url_open(callback_url, allow_redirects=False)
            self.assertEqual(rejected.status_code, 502)
            self.assertEqual(rejected.headers["Cache-Control"], "no-store")
            self.assertNotIn("rejected-fixture-code", rejected.text)
            self.assertNotIn("private fixture", rejected.text)
            self.assertFalse(self.env["ir.config_parameter"].sudo().get_str(BUYER_GRANT_PARAMETER))
            self.assertEqual(self.url_open(callback_url, allow_redirects=False).status_code, 400)
            self.assertEqual(len(fake_send.requests), 1)

    def _start_consent(self, settings_id: int) -> dict[str, list[str]]:
        result = self.make_jsonrpc_request(
            "/web/dataset/call_kw/res.config.settings/action_connect_ebay_buyer",
            {"model": "res.config.settings", "method": "action_connect_ebay_buyer", "args": [[settings_id]], "kwargs": {}},
        )
        consent_url = urlsplit(result["url"])
        self.assertEqual(consent_url.netloc, "auth.ebay.com")
        return parse_qs(consent_url.query)
