import json
import os
from base64 import b64decode
from itertools import pairwise
from unittest.mock import patch

from lxml import etree
from odoo import Command
from odoo.addons.direct_scanner.models.direct_scanner import ScanMatch
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import HttpCase, new_test_user, tagged
from reportlab.graphics.barcode.code128 import _patterns

CODE_B_START = 104
CODE_B_FNC3 = 96


@tagged("post_install", "-at_install")
class TestDirectScanner(HttpCase):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.staff = new_test_user(cls.env, "scanner_staff", groups="base.group_user")
        cls.portal = new_test_user(cls.env, "scanner_portal", groups="base.group_portal")
        for user in cls.staff | cls.portal:
            cls.env["res.users.settings"]._find_or_create_for_user(user)

    def _enabled_in_browser(self) -> bool:
        self.authenticate(self.staff.login, self.staff.login)
        response = self.url_open(
            "/web/session/get_session_info", data=json.dumps({"params": {}}), headers={"Content-Type": "application/json"}
        )
        return response.json()["result"]["direct_scanner_enabled"]

    def _practice_session(self, lane: str | None, user: "odoo.model.res_users | None") -> dict:
        self.authenticate(user.login if user else None, user.login if user else None)
        scanner = self.env["direct.scanner"]
        labels = [{"group": "Sample job", "name": "Sample label", "code": "DEMO-123"}]
        with patch.dict(os.environ), patch.object(type(scanner), "_practice_labels", return_value=labels) as provide:
            if lane is None:
                os.environ.pop("PLATFORM_INSTANCE", None)
            else:
                os.environ["PLATFORM_INSTANCE"] = lane
            response = self.url_open(
                "/web/session/get_session_info",
                data=json.dumps({"params": {}}),
                headers={"Content-Type": "application/json"},
            ).json()
            if lane == "preview" and user == self.staff:
                provide.assert_called_once()
            else:
                provide.assert_not_called()
        return response

    def test_preview_shares_practice_labels_with_signed_in_staff(self) -> None:
        self.assertEqual(
            self._practice_session("preview", self.staff)["result"]["direct_scanner_practice_labels"],
            [{"group": "Sample job", "name": "Sample label", "code": "DEMO-123"}],
        )

    def test_testing_does_not_share_practice_labels(self) -> None:
        self.assertNotIn("direct_scanner_practice_labels", self._practice_session("testing", self.staff)["result"])

    def test_production_does_not_share_practice_labels(self) -> None:
        for lane in ("prod", "production"):
            with self.subTest(lane=lane):
                self.assertNotIn("direct_scanner_practice_labels", self._practice_session(lane, self.staff)["result"])

    def test_missing_platform_does_not_share_practice_labels(self) -> None:
        self.assertNotIn("direct_scanner_practice_labels", self._practice_session(None, self.staff)["result"])

    def test_unknown_platform_does_not_share_practice_labels(self) -> None:
        for lane in ("unknown", "Preview", "preview "):
            with self.subTest(lane=lane):
                self.assertNotIn("direct_scanner_practice_labels", self._practice_session(lane, self.staff)["result"])

    def test_preview_does_not_share_practice_labels_with_portal_users(self) -> None:
        self.assertNotIn("direct_scanner_practice_labels", self._practice_session("preview", self.portal)["result"])

    def test_preview_does_not_share_practice_labels_when_signed_out(self) -> None:
        response = self._practice_session("preview", None)
        self.assertIn("error", response)
        self.assertNotIn("direct_scanner_practice_labels", json.dumps(response))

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
            self.assertEqual(
                scanner.with_user(self.staff).find("1G07C02"), [{"label": match.label, "action": match.action, "related": []}]
            )
            for empty in ("", " ", False, None):
                self.assertEqual(scanner.with_user(self.staff).find(empty), [])
            with self.assertRaises(AccessError):
                scanner.with_user(self.portal).find("1G07C02")

    def test_setup_guides_list_the_company_scanners_first_with_the_default_on_top(self) -> None:
        self.env["direct.scanner.model"].search([]).sequence = 1
        default, other, unused, earlier = self.env["direct.scanner.model"].create(
            [{"name": name, "sequence": sequence} for name, sequence in (("Z", 9), ("A", 9), ("B", 9), ("C", 0))]
        )
        self.env["direct.scanner.setup.code"].create(
            [{"model_id": default.id, "mode": mode, "name": mode, "value": "PAP."} for mode in ("direct", "keyboard")]
        )
        self.env.company.write({"direct_scanner_model_id": default.id, "direct_scanner_other_model_ids": (other | earlier).ids})
        guides = self.env["direct.scanner"].with_user(self.staff).setup_guides()
        company_ids = [guide["id"] for guide in guides if guide["is_company_model"]]
        self.assertEqual(company_ids, [default.id, earlier.id, other.id])
        self.assertEqual([guide["id"] for guide in guides][: len(company_ids)], company_ids)
        self.assertEqual([guide["id"] for guide in guides][-1], unused.id)
        self.assertEqual([step["name"] for step in guides[0]["direct"]], ["direct"])
        self.assertEqual([step["name"] for step in guides[0]["keyboard"]], ["keyboard"])

    def test_scanner_models_give_the_browser_their_usb_ids_as_numbers(self) -> None:
        scanner_model = self.env["direct.scanner.model"].create({"name": "Z", "usb_vendor_id": "0C2E", "usb_product_id": "1234"})
        guide = scanner_model._setup_steps()
        self.assertEqual((guide["usb_vendor_id"], guide["usb_product_id"]), (0x0C2E, 0x1234))
        self.assertIsNone(self.env["direct.scanner.model"].create({"name": "Unknown"})._setup_steps()["usb_vendor_id"])

    def test_usb_ids_are_four_hex_digits_and_a_product_needs_its_maker(self) -> None:
        invalid = (
            {"usb_vendor_id": "0x0c2e"},
            {"usb_vendor_id": "c2e"},
            {"usb_vendor_id": "wxyz"},
            {"usb_vendor_id": "0c2e", "usb_product_id": "12345"},
            {"usb_product_id": "1234"},
        )
        for values in invalid:
            with self.subTest(values=values), self.assertRaises(ValidationError):
                self.env["direct.scanner.model"].create({"name": "Z", **values})

    def test_setup_codes_use_leading_fnc3_by_default(self) -> None:
        codes = self.env["direct.scanner.setup.code"].search([("fnc3_at_end", "=", False)])
        self.assertTrue(codes)
        for code in codes:
            with self.subTest(code=code.value):
                start, programming, *text, _checksum, _stop = self._symbols_drawn(code._image())
                self.assertEqual((start, programming), (CODE_B_START, CODE_B_FNC3))
                self.assertEqual("".join(chr(symbol + 32) for symbol in text), code.value)

    def test_voyager_reread_delay_follows_presentation_and_matches_the_guide(self) -> None:
        delay = self.env.ref("direct_scanner.honeywell_voyager_1472g_reread_delay")
        presentation = self.env.ref("direct_scanner.honeywell_voyager_1472g_presentation")
        steps = delay.model_id._setup_steps()["direct"]
        presentation_index = next(index for index, step in enumerate(steps) if step["id"] == presentation.id)
        step = steps[presentation_index + 1]
        self.assertEqual(step["id"], delay.id)
        # https://inquirecontent2.ingrammicro.com/User-Manual/1064630308.pdf#page=100
        self.assertEqual(
            self._symbols_drawn(step["image"]),
            [CODE_B_START, 94, 36, 44, 57, 50, 50, 36, 17, 16, 16, 16, 14, CODE_B_FNC3, 65, 106],
        )

    @staticmethod
    def _symbols_drawn(image: str) -> list[int]:
        svg = etree.fromstring(b64decode(image.partition(",")[2]))
        bars = [rect for rect in svg.iter("{*}rect") if "fill: rgb(0%,0%,0%)" in rect.get("style", "")]
        edges = [edge for bar in bars for edge in (float(bar.get("x")), float(bar.get("x")) + float(bar.get("width")))]
        module = min(after - before for before, after in pairwise(edges))
        widths = "".join(str(round((after - before) / module)) for before, after in pairwise(edges))
        symbols = {"".join(str(" abcd".index(width)) for width in pattern.lower()): symbol for symbol, pattern in _patterns.items()}
        return [symbols[widths[start : start + 6]] for start in range(0, len(widths) - 7, 6)] + [symbols[widths[-7:]]]

    def _setup_card(self, scanner_model: "odoo.model.direct_scanner_model") -> etree._Element:
        self.authenticate(self.staff.login, self.staff.login)
        response = self.url_open(f"/report/html/direct_scanner.setup_card/{scanner_model.id}")
        response.raise_for_status()
        return etree.fromstring(response.content, etree.HTMLParser())

    def test_setup_card_prints_each_mode_codes_in_sequence_order(self) -> None:
        scanner_model = self.env["direct.scanner.model"].create({"name": "Z"})
        codes = self.env["direct.scanner.setup.code"].create(
            [
                {"model_id": scanner_model.id, "mode": mode, "sequence": sequence, "name": value, "value": value}
                for mode, sequence, value in (("direct", 2, "D2"), ("direct", 1, "D1"), ("keyboard", 2, "K2"), ("keyboard", 1, "K1"))
            ]
        )
        by_value = {code.value: code._image() for code in codes}
        card = self._setup_card(scanner_model)
        for mode, values in (("direct", ["D1", "D2"]), ("keyboard", ["K1", "K2"])):
            with self.subTest(mode=mode):
                printed = card.xpath(f"//section[@data-mode='{mode}']//img/@src")
                self.assertEqual(printed, [by_value[value] for value in values])

    def test_setup_card_of_a_keyboard_only_model_says_so_and_prints_no_codes(self) -> None:
        scanner_model = self.env["direct.scanner.model"].create(
            {
                "name": "Typer",
                "supports_hid_pos": False,
                "setup_code_ids": [Command.create({"mode": "keyboard", "name": "Trigger", "value": "PAP."})],
            }
        )
        card = self._setup_card(scanner_model)
        self.assertIn("types like a keyboard", "".join(card.xpath("//div[@class='page']//text()")))
        self.assertFalse(card.xpath("//img[starts-with(@src, 'data:image/svg')]"))

    def test_field_lookup_says_whether_the_field_allows_the_record(self) -> None:
        scanner, partner = self.env["direct.scanner"], self.staff.partner_id
        with patch.object(type(scanner), "_find_field_record", return_value=partner):
            find = scanner.with_user(self.staff).find_for_field
            found = {"id": partner.id, "display_name": partner.display_name}
            self.assertEqual(find("res.partner", "CODE", []), found | {"fits": True})
            self.assertEqual(find("res.partner", "CODE", [["id", "!=", partner.id]]), found | {"fits": False})
            with self.assertRaises(AccessError):
                scanner.with_user(self.portal).find_for_field("res.partner", "CODE", [])
        self.assertIsNone(scanner.with_user(self.staff).find_for_field("res.partner", "CODE", []))

    def test_firmware_activity_follows_a_serial_across_stations_and_closes_after_an_update(self) -> None:
        self.env["res.config.settings"].create({"direct_scanner_enabled": True}).execute()
        model = self.env.ref("direct_scanner.honeywell_voyager_1472g")
        minimum = model.minimum_base_firmware
        old = f"{minimum[:2]}{int(minimum[2:8]) - 1:06d}{minimum[8:]}"
        first_station = "11111111-1111-4111-8111-111111111111"
        second_station = "22222222-2222-4222-8222-222222222222"
        scanner = self.env["direct.scanner"].with_user(self.staff)
        reading = {"kind": "base", "serial": "BASE-001", "version": old}
        self.assertEqual(scanner.record_firmware(0xFEDC, first_station, reading), {"status": "outdated", "minimum": minimum})
        device = self.env["direct.scanner.device"].search([("serial", "=", reading["serial"])])
        activity = device.activity_ids
        self.assertTrue(activity)
        self.assertEqual(scanner.record_firmware(0xFEDC, second_station, reading)["status"], "outdated")
        self.assertEqual(device.station, second_station[:13])
        self.assertEqual(device.user_id, self.staff)
        self.assertEqual(device.activity_ids, activity)
        for unknown in ("unrecognized", f"XX{minimum[2:]}", f"{minimum[:-1]}"):
            self.assertEqual(scanner.record_firmware(0xFEDC, second_station, {**reading, "version": unknown})["status"], "unknown")
            self.assertEqual(device.activity_ids, activity)
        self.assertEqual(scanner.record_firmware(0xFEDC, second_station, {**reading, "version": minimum})["status"], "current")
        self.assertFalse(device.activity_ids)
        with self.assertRaises(AccessError):
            device.with_user(self.staff).firmware = old
        with self.assertRaises(AccessError):
            model.with_user(self.staff).minimum_base_firmware = old
        with self.assertRaises(AccessError):
            scanner.with_user(self.portal).record_firmware(0xFEDC, second_station, reading)

    def test_a_scanner_without_a_minimum_is_recorded_and_never_gets_an_activity(self) -> None:
        self.env["res.config.settings"].create({"direct_scanner_enabled": True}).execute()
        scanner = self.env["direct.scanner"].with_user(self.staff)
        station = "11111111-1111-4111-8111-111111111111"
        reading = {"kind": "scanner", "serial": "SCANNER-001", "product": "Voyager XP 1472g"}
        self.assertEqual(scanner.record_firmware(0x1193, station, reading)["status"], "unknown")
        self.assertEqual(scanner.record_firmware(0x1193, station, {**reading, "version": "FK000221BAA"})["status"], "no_minimum")
        device = self.env["direct.scanner.device"].search([("serial", "=", reading["serial"])])
        self.assertEqual(device.firmware, "FK000221BAA")
        self.assertFalse(device.activity_ids)

    def test_firmware_prefers_an_exact_model_and_skips_an_unrecognized_scanner(self) -> None:
        self.env["res.config.settings"].create({"direct_scanner_enabled": True}).execute()
        models = self.env["direct.scanner.model"]
        model = models.create({"name": "Corded scanner", "usb_vendor_id": "0c2e", "usb_product_id": "fedd"})
        scanner = self.env["direct.scanner"].with_user(self.staff)
        station = "11111111-1111-4111-8111-111111111111"
        reading = {"kind": "scanner", "serial": "CORDED-001", "version": "FX000221BAA", "product": "Voyager XP 1470g"}
        self.assertEqual(scanner.record_firmware(0xFEDD, station, reading), {"status": "no_minimum"})
        devices = self.env["direct.scanner.device"]
        self.assertEqual(devices.search([("serial", "=", reading["serial"])]).model_id, model)
        unknown = {**reading, "serial": "UNKNOWN-001", "product": "Unknown scanner"}
        self.assertEqual(scanner.record_firmware(0xFEDF, station, unknown), {"status": "unknown"})
        self.assertFalse(devices.search([("serial", "=", unknown["serial"])]))

    def test_a_base_still_warns_in_a_different_company_without_overwriting_its_record(self) -> None:
        self.env["res.config.settings"].create({"direct_scanner_enabled": True}).execute()
        minimum = self.env.ref("direct_scanner.honeywell_voyager_1472g").minimum_base_firmware
        old = f"{minimum[:2]}{int(minimum[2:8]) - 1:06d}{minimum[8:]}"
        reading = {"kind": "base", "serial": "BASE-COMPANY", "version": old}
        station = "11111111-1111-4111-8111-111111111111"
        scanner = self.env["direct.scanner"].with_user(self.staff)
        self.assertEqual(scanner.record_firmware(0x1193, station, reading)["status"], "outdated")

        other_company = self.env["res.company"].create({"name": "Other Scanner Company"})
        other_staff = new_test_user(
            self.env,
            "scanner_other_staff",
            groups="base.group_user",
            company_id=other_company.id,
            company_ids=[Command.set(other_company.ids)],
        )
        other_scanner = scanner.with_user(other_staff).with_context(allowed_company_ids=other_company.ids)
        self.assertEqual(other_scanner.record_firmware(0x1193, station, reading)["status"], "outdated")
        device = self.env["direct.scanner.device"].search([("serial", "=", reading["serial"])])
        self.assertEqual(device.user_id, self.staff)
        self.assertEqual(device.company_id, self.staff.company_id)
        self.assertEqual(len(device.activity_ids), 1)

    def _record_outdated_base(self) -> "odoo.model.direct_scanner_device":
        self.env["res.config.settings"].create({"direct_scanner_enabled": True}).execute()
        minimum = self.env.ref("direct_scanner.honeywell_voyager_1472g").minimum_base_firmware
        old = f"{minimum[:2]}{int(minimum[2:8]) - 1:06d}{minimum[8:]}"
        reading = {"kind": "base", "serial": "BASE-ASSIGNMENT", "version": old}
        scanner = self.env["direct.scanner"].with_user(self.staff)
        scanner.record_firmware(0x1193, "11111111-1111-4111-8111-111111111111", reading)
        return self.env["direct.scanner.device"].search([("serial", "=", reading["serial"])])

    def test_firmware_activity_uses_the_activity_type_default_user_and_respects_reassignment(self) -> None:
        activity_type = self.env.ref("direct_scanner.activity_scanner_firmware")
        manager = new_test_user(self.env, "firmware_manager", groups="base.group_system")
        activity_type.default_user_id = manager
        device = self._record_outdated_base()
        activity = device.activity_ids
        self.assertEqual(activity.user_id, manager)

        reassigned = new_test_user(self.env, "firmware_reassigned", groups="base.group_system")
        activity.sudo().user_id = reassigned
        self.assertEqual(self._record_outdated_base().activity_ids, activity)
        self.assertEqual(activity.user_id, reassigned)

    def test_firmware_activity_uses_the_activity_type_role(self) -> None:
        manager = new_test_user(self.env, "firmware_role_member", groups="base.group_system")
        role = self.env["res.role"].create({"name": "Scanner Managers", "user_ids": [Command.link(manager.id)]})
        self.env.ref("direct_scanner.activity_scanner_firmware").default_role_id = role
        device = self._record_outdated_base()
        activity = device.activity_ids
        self.assertEqual(activity.role_id, role)
        self.assertFalse(activity.user_id)
        self.assertEqual(self._record_outdated_base().activity_ids, activity)
        self.assertFalse(activity.user_id)

    def test_firmware_activity_falls_back_to_an_admin_who_has_logged_in(self) -> None:
        signed_in = new_test_user(self.env, "firmware_signed_in", groups="base.group_system")
        self.authenticate(signed_in.login, signed_in.login)
        self.assertTrue(signed_in.login_date)
        activity_type = self.env.ref("direct_scanner.activity_scanner_firmware")
        device = self._record_outdated_base()
        self.assertEqual(device.activity_ids.user_id, signed_in)

        device.activity_ids.action_feedback()
        activity_type.default_user_id = self.staff
        self.assertEqual(self._record_outdated_base().activity_ids.user_id, signed_in)

        device.activity_ids.action_feedback()
        unreadable_role = self.env["res.role"].create({"name": "Scanner Staff", "user_ids": [Command.link(self.staff.id)]})
        activity_type.write({"default_user_id": False, "default_role_id": unreadable_role.id})
        activity = self._record_outdated_base().activity_ids
        self.assertEqual(activity.user_id, signed_in)
        self.assertFalse(activity.role_id)

    def test_firmware_read_is_kept_if_its_activity_type_was_deleted(self) -> None:
        self.env.ref("direct_scanner.activity_scanner_firmware").unlink()
        device = self._record_outdated_base()
        self.assertTrue(device.firmware)
        self.assertFalse(device.activity_ids)
