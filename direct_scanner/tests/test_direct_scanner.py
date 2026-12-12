import json
from unittest.mock import patch

from odoo.addons.direct_scanner.models.direct_scanner import ScanMatch
from odoo.exceptions import AccessError
from odoo.tests import HttpCase, new_test_user, tagged


@tagged("post_install", "-at_install")
class TestDirectScanner(HttpCase):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.staff = new_test_user(cls.env, "scanner_staff", groups="base.group_user")
        cls.portal = new_test_user(cls.env, "scanner_portal", groups="base.group_portal")

    def _enabled_in_browser(self) -> bool:
        self.authenticate(self.staff.login, self.staff.login)
        response = self.url_open(
            "/web/session/get_session_info", data=json.dumps({"params": {}}), headers={"Content-Type": "application/json"}
        )
        return response.json()["result"]["direct_scanner_enabled"]

    def test_scanner_stays_off_until_the_setting_is_saved(self) -> None:
        self.assertFalse(self._enabled_in_browser())
        self.env["res.config.settings"].create({"direct_scanner_enabled": True}).execute()
        self.assertTrue(self._enabled_in_browser())

    def test_record_match_opens_that_record(self) -> None:
        action = ScanMatch.for_record("staff contact", self.staff.partner_id).action
        self.assertEqual(self.env[action["res_model"]].browse(action["res_id"]), self.staff.partner_id)
        self.assertEqual([view_type for _view, view_type in action["views"]], ["form"])

    def test_lookup_returns_product_matches_to_staff_only(self) -> None:
        scanner = self.env["direct.scanner"]
        match = ScanMatch("shelf 1G07C02", {"type": "ir.actions.act_window_close"})
        with patch.object(type(scanner), "_find_matches", return_value=[match]):
            self.assertEqual(scanner.with_user(self.staff).find("1G07C02"), [{"label": match.label, "action": match.action}])
            for empty in ("", " ", False, None):
                self.assertEqual(scanner.with_user(self.staff).find(empty), [])
            with self.assertRaises(AccessError):
                scanner.with_user(self.portal).find("1G07C02")
