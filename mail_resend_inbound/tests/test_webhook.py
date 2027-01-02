import base64
import hmac
import json
import os
import time
from unittest.mock import patch

from odoo.addons.mail_resend_inbound import resend_api
from odoo.addons.mail_resend_inbound.controllers import webhook
from odoo.addons.mail_resend_inbound.tests.fixtures.resend import LIVE_ENVIRONMENT
from odoo.tests import HttpCase, tagged

ROUTE = "/mail_resend_inbound/webhook"


@tagged("post_install", "-at_install")
class TestWebhook(HttpCase):
    def setUp(self) -> None:
        super().setUp()
        self.enterContext(patch.dict(os.environ, LIVE_ENVIRONMENT))

    def _post(self, event_type: str = "email.received", age: int = 0, signed_body: bytes | None = None) -> int:
        body = json.dumps({"type": event_type, "data": {"email_id": "made-up-id"}}).encode()
        timestamp = str(int(time.time()) - age)
        key = base64.b64decode(os.environ[resend_api.WEBHOOK_SIGNING_VARIABLE].removeprefix("whsec_"))
        signature = base64.b64encode(hmac.digest(key, f"msg.{timestamp}.".encode() + (signed_body or body), "sha256")).decode()
        headers = {"Content-Type": "application/json", "svix-id": "msg", "svix-timestamp": timestamp}
        return self.url_open(ROUTE, data=body, headers={**headers, "svix-signature": f"v1,{signature}"}).status_code

    def _saved(self) -> int:
        return self.env["mail.resend.inbound"].search_count([])

    def test_signature_matches_the_published_example(self) -> None:
        headers = {
            "svix-id": "msg_loFOjxBNrRLzqYUf",
            "svix-timestamp": "1731705121",
            "svix-signature": "v1,rAvfW3dJ/X/qxhsaXPOyyCGmRKsaKWcsNccKXlIktD0=",
        }
        body = b'{"event_type":"ping","data":{"success":true}}'
        secret = "whsec_" + base64.b64encode(bytes.fromhex("a652779e6c820c604a2276af74e2b5e63b25")).decode()
        with (
            patch.dict(os.environ, {resend_api.WEBHOOK_SIGNING_VARIABLE: secret}),
            patch.object(resend_api.time, "time", return_value=1731705121),
        ):
            self.assertTrue(resend_api.is_signature_valid(headers, body))
            self.assertFalse(resend_api.is_signature_valid(headers, body + b" "))

    def test_a_signed_call_saves_one_row_and_starts_the_job(self) -> None:
        cron = self.env.ref("mail_resend_inbound.ir_cron_process_received")
        triggers = self.env["ir.cron.trigger"].search_count([("cron_id", "=", cron.id)])
        with patch.object(resend_api, "_get") as fetch:
            self.assertEqual((self._post(), self._post()), (200, 200))
        self.assertEqual(self._saved(), 1)
        self.assertEqual(self.env["ir.cron.trigger"].search_count([("cron_id", "=", cron.id)]), triggers + 1)
        fetch.assert_not_called()

    def test_unsigned_old_and_other_calls_save_nothing(self) -> None:
        self.assertEqual(self._post(signed_body=b"another body"), 401)
        self.assertEqual(self._post(age=resend_api.SIGNATURE_TOLERANCE_SECONDS + 60), 401)
        self.assertEqual(self._post(age=-resend_api.SIGNATURE_TOLERANCE_SECONDS - 60), 401)
        self.assertEqual(self._post(event_type="email.sent"), 200)
        self.assertEqual(self._saved(), 0)

    def test_an_oversized_body_is_refused_before_the_signature_is_checked(self) -> None:
        with patch.object(resend_api, "is_signature_valid") as check:
            self.assertEqual(self.url_open(ROUTE, data=b" " * (webhook.MAX_EVENT_BYTES + 1)).status_code, 413)
        check.assert_not_called()

    def test_only_a_live_production_database_answers(self) -> None:
        with patch.dict(os.environ, {"PLATFORM_INSTANCE": "preview"}):
            self.assertEqual(self._post(), 404)
        for unusable in ("", "whsec_", "whsec_not base64"):
            with patch.dict(os.environ, {resend_api.WEBHOOK_SIGNING_VARIABLE: unusable}):
                self.assertEqual(self.url_open(ROUTE, data=b"{}").status_code, 404)
        with patch.dict(os.environ, {resend_api.API_KEY_VARIABLE: ""}):
            self.assertEqual(self._post(), 404)
        self.env["ir.config_parameter"].set_bool("database.is_neutralized", value=True)
        self.assertEqual(self._post(), 404)
        self.assertEqual(self._saved(), 0)
