import json
import warnings
from dataclasses import replace
from io import BytesIO
from unittest.mock import Mock, patch

from odoo import Command, api
from odoo.addons.bus.models.bus import channel_with_db
from odoo.addons.bus.tools.notifications import json_dump
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import HttpCase, TransactionCase, tagged
from odoo.tools import mute_logger
from odoo.tools.pdf import PdfReader
from psycopg2 import IntegrityError
from pypdf import PdfWriter
from pypdf.generic import ContentStream
from reportlab.pdfgen import canvas

from .. import transport
from ..models import routing
from ..models.printers import physical_size
from ..paper import pdf_on_driver_paper, placement_on_paper

ZEBRA_DPI = 203


@tagged("post_install", "-at_install")
class TestRouting(TransactionCase):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.admin = cls.env.ref("base.user_admin")
        cls.people = (
            cls.env["res.users"]
            .with_context(no_reset_password=True)
            .create(
                [
                    {"name": name, "login": f"print-fixture-{name}", "group_ids": [Command.set([cls.env.ref("base.group_user").id])]}
                    for name in ("one", "two")
                ]
            )
        )
        cls.paper = cls.env["report.paperformat"].create(
            {"name": "Fixture label", "format": "custom", "page_width": 50, "page_height": 25}
        )
        cls.alias = cls.env["report.paperformat"].create(
            {"name": "Alias label", "format": "custom", "page_width": 25, "page_height": 50}
        )
        cls.letter = cls.env["report.paperformat"].create({"name": "Named Letter", "format": "Letter"})
        cls.printers = cls.env["printnode.printer"].create(
            [{"external_id": 42 + index, "name": f"Fixture {index}"} for index in range(2)]
        )
        cls.report = cls.env["ir.actions.report"].create(
            {
                "name": "Fixture report",
                "model": "res.partner",
                "report_type": "qweb-pdf",
                "report_name": "printnode_direct_print.fixture",
                "paperformat_id": cls.paper.id,
                "printnode_direct": True,
            }
        )

    def setUp(self) -> None:
        super().setUp()
        self.service = self.env["printnode.routing"].with_user(self.people[0])
        self.preference = (
            self.env["printnode.preference"]
            .with_user(self.people[0])
            .create(
                {
                    "paperformat_id": self.paper.id,
                    "printer_id": self.printers[0].id,
                }
            )
        )
        self.client = Mock()
        width, height = physical_size(self.paper)
        self.live_printer = {
            "id": self.printers[0].external_id,
            "name": "Receiving",
            "state": "online",
            "computer": {"name": "Desk", "state": "connected"},
            "capabilities": {"papers": {"fixture-paper": [height, width]}},
        }
        self.client.printer.return_value = self.live_printer
        self.client.submit.return_value = 73
        self.patch_client = patch.object(type(self.service), "_client", return_value=self.client)
        self.patch_client.start()
        self.addCleanup(self.patch_client.stop)
        self.saved_callbacks = self.cr.postcommit
        self.cr.postcommit = type(self.saved_callbacks)()
        self.addCleanup(setattr, self.cr, "postcommit", self.saved_callbacks)

    def _prepare(self, **kwargs: object) -> dict:
        return self.service._prepare_print(b"%PDF-fixture", self.paper, content_type="pdf", title="Fixture label", **kwargs)

    def test_same_size_alias_and_other_company_keep_one_personal_route(self) -> None:
        self.assertEqual(self.service._resolve_printer(self.alias), self.printers[0])
        company = self.env["res.company"].create({"name": "Other fixture company"})
        self.people[0].sudo().company_ids = [Command.link(company.id)]
        switched = self.service.with_context(allowed_company_ids=[company.id])
        self.assertEqual(switched._resolve_printer(self.alias), self.printers[0])
        with self.assertRaises(UserError):
            self.service.with_user(self.people[1])._resolve_printer(self.paper)
        self.env["printnode.preference"].with_user(self.people[1]).create(
            {
                "paperformat_id": self.paper.id,
                "printer_id": self.printers[1].id,
            }
        )
        self.assertEqual(self.service.with_user(self.people[1])._resolve_printer(self.paper), self.printers[1])

    def test_preferences_are_isolated_including_forged_owner_and_sudo_writes(self) -> None:
        other = self.preference.with_user(self.people[1])
        self.assertFalse(other.search([("id", "=", self.preference.id)]))
        for operation in [
            lambda: other.read(["printer_id"]),
            lambda: other.write({"printer_id": self.printers[1].id}),
            other.unlink,
        ]:
            with self.assertRaises(AccessError):
                operation()
        for model in [other, other.sudo()]:
            with self.assertRaises(AccessError):
                model.create({"user_id": self.people[0].id, "paperformat_id": self.letter.id, "printer_id": self.printers[0].id})
            with self.assertRaises(AccessError):
                model.write({"user_id": self.people[1].id})
            with self.assertRaises(AccessError):
                model.with_context(default_user_id=self.people[0].id).create(
                    {"paperformat_id": self.letter.id, "printer_id": self.printers[0].id}
                )

    def test_user_preferences_save_and_remove_only_the_signed_in_users_rows(self) -> None:
        person = self.people[1].with_user(self.people[1])
        self.assertFalse(self.people[0].with_user(person).read(["printnode_preference_ids"])[0]["printnode_preference_ids"])
        person.web_save(
            {"printnode_preference_ids": [Command.create({"paperformat_id": self.paper.id, "printer_id": self.printers[1].id})]},
            {"printnode_preference_ids": {"fields": {"printer_id": {}}}},
        )
        own = person.printnode_preference_ids
        self.assertEqual(own.printer_id, self.printers[1])
        for command in (
            Command.update(self.preference.id, {"printer_id": self.printers[1].id}),
            Command.delete(self.preference.id),
            Command.unlink(self.preference.id),
            Command.link(self.preference.id),
            Command.set([self.preference.id]),
            Command.update(own.id, {"user_id": self.people[0].id}),
        ):
            for preferences in (person, person.sudo()):
                with self.subTest(command=command, sudo=preferences.env.su), self.assertRaises(AccessError), self.cr.savepoint():
                    preferences.write({"printnode_preference_ids": [command]})
        person.web_save({"printnode_preference_ids": [Command.delete(own.id)]}, {})
        self.assertFalse(own.exists())
        self.assertEqual(self.preference.printer_id, self.printers[0])

    def test_user_preferences_reject_duplicate_physical_size(self) -> None:
        person = self.people[0].with_user(self.people[0])
        with self.assertRaises(IntegrityError), mute_logger("odoo.sql_db"), self.cr.savepoint():
            person.write(
                {"printnode_preference_ids": [Command.create({"paperformat_id": self.alias.id, "printer_id": self.printers[1].id})]}
            )
        self.assertEqual(person.printnode_preference_ids, self.preference)

    def test_printer_admin_can_assign_staff_preferences_without_settings(self) -> None:
        printer_admin = self.people[1]
        printer_admin.sudo().group_ids = [Command.link(self.env.ref("printnode_direct_print.group_printer_admin").id)]
        self.assertFalse(printer_admin.has_group("base.group_system"))

        staff = self.people[0]
        self.assertIn(staff.id, dict(self.env["res.users"].with_user(printer_admin).name_search(staff.name)))
        preference = self.preference.with_user(printer_admin)
        self.assertEqual(preference.search([("id", "=", preference.id)]), preference)
        self.assertEqual(preference.read(["user_id"])[0]["user_id"][0], self.people[0].id)
        with self.assertRaises(AccessError), self.cr.savepoint():
            printer_admin.with_user(printer_admin).write(
                {"printnode_preference_ids": [Command.update(preference.id, {"printer_id": self.printers[1].id})]}
            )
        preference.write({"printer_id": self.printers[1].id})
        self.assertEqual(preference.printer_id, self.printers[1])
        new_preference = preference.create(
            {"user_id": self.people[0].id, "paperformat_id": self.letter.id, "printer_id": self.printers[0].id}
        )
        self.assertEqual(new_preference.user_id, self.people[0])
        for record in (preference, preference.sudo()):
            with self.assertRaises(AccessError):
                record.unlink()
        with self.assertRaises(AccessError):
            self.printers[0].with_user(printer_admin).write({"printer_dpi": ZEBRA_DPI})

    def test_printer_admin_menu_exposes_staff_preferences_and_settings_keeps_driver_controls(self) -> None:
        printer_admin = self.people[1]
        printer_admin.sudo().group_ids = [Command.link(self.env.ref("printnode_direct_print.group_printer_admin").id)]
        menus = self.env["ir.ui.menu"]
        printers_app = self.env.ref("printnode_direct_print.menu_printer_settings").id
        preferences_menu = self.env.ref("printnode_direct_print.menu_admin_printers").id
        driver_menu = self.env.ref("printnode_direct_print.menu_printer_driver_settings").id

        staff_menus = menus.with_user(self.people[0]).load_menus(debug=False)
        self.assertNotIn(printers_app, staff_menus)
        admin_menus = menus.with_user(printer_admin).load_menus(debug=False)
        self.assertIn(preferences_menu, admin_menus[printers_app]["children"])
        self.assertNotIn(driver_menu, admin_menus)
        settings_menus = menus.with_user(self.admin).load_menus(debug=False)
        self.assertIn(preferences_menu, settings_menus[printers_app]["children"])
        self.assertIn(driver_menu, settings_menus[printers_app]["children"])

    def test_settings_admin_can_read_edit_and_delete_staff_preferences(self) -> None:
        preference = self.preference.with_user(self.admin)
        self.assertEqual(preference.printer_id, self.printers[0])
        preference.printer_id = self.printers[1]
        self.assertEqual(self.service._resolve_printer(self.paper), self.printers[1])
        preference.unlink()
        self.assertFalse(preference.exists())

    def test_named_letter_and_size_picker_use_native_dimensions_without_aliases(self) -> None:
        choices = self.env["printnode.preference"]._paperformat_domain()[0][2]
        sizes = [physical_size(paper) for paper in self.env["report.paperformat"].browse(choices)]
        self.assertIn(physical_size(self.paper), sizes)
        self.assertEqual(len(sizes), len(set(sizes)))
        self.env["printnode.preference"].with_user(self.people[0]).create(
            {
                "paperformat_id": self.letter.id,
                "printer_id": self.printers[1].id,
            }
        )
        self.assertEqual(self.service._resolve_printer(self.letter), self.printers[1])
        field = self.env["printnode.preference"]._fields["paperformat_id"]
        picker = self.env["report.paperformat"].with_context(**field.context)
        self.assertEqual(picker.browse(self.paper.id).display_name, "25 × 50 mm (Fixture label)")
        self.assertEqual(self.paper.display_name, "Fixture label")
        for typed in ("25 × 50 mm", "25x50", "25 X 50"):
            found = picker.search([("display_name", "ilike", typed), ("id", "in", choices)])
            self.assertEqual(found, self.paper, typed)
        bad = self.env["report.paperformat"].create({"name": "No size", "format": "custom"})
        with self.assertRaises(ValidationError):
            physical_size(bad)

    def test_missing_route_is_a_visible_error_and_never_a_silent_noop(self) -> None:
        with self.assertRaises(UserError) as error:
            self.service.with_user(self.people[1])._prepare_print(b"%PDF-fixture", self.paper, content_type="pdf", title="Missing")
        self.assertIn(str(self.paper.page_width), str(error.exception))
        self.client.submit.assert_not_called()
        self.client.printer.assert_not_called()
        self.assertNotIn(routing.BATCH_KEY, self.cr.postcommit.data)

    def test_printer_discovery_ignores_caller_defaults_for_printer_settings(self) -> None:
        self.client.printers.return_value = [{"id": 4242, "name": "New label", "computer": {"name": "Desk"}}]
        self.env["printnode.printer"].with_user(self.people[0]).with_context(
            default_printer_dpi=999, default_paper_ids=[Command.create({"name": "w162h288"})]
        ).action_discover()
        printer = self.env["printnode.printer"].search([("external_id", "=", 4242)])
        self.assertEqual((printer.printer_dpi, printer.paper_ids.ids), (0, []))

    def test_printer_discovery_is_explicit_and_keeps_stale_choices(self) -> None:
        self.preference.read(["printer_id", "paperformat_id"])
        self.client.printers.assert_not_called()
        self.client.printers.return_value = [self.live_printer]
        found = self.env["printnode.printer"].with_user(self.people[0]).action_discover()
        self.assertIn(self.live_printer["computer"]["name"], self.preference.printer_id.name)
        self.assertEqual(found["params"]["type"], "success")
        self.assertIn("1", found["params"]["message"])
        self.client.printers.return_value = []
        none = self.env["printnode.printer"].with_user(self.people[0]).action_discover()
        self.assertEqual(none["params"]["type"], "warning")
        self.assertEqual(none["params"]["next"]["tag"], "reload")
        self.client.printers.side_effect = transport.Unconfirmed()
        with self.assertRaises(UserError):
            self.env["printnode.printer"].with_user(self.people[0]).action_discover()
        self.assertEqual(self.preference.printer_id.external_id, self.live_printer["id"])

    def test_dimension_fields_cannot_forge_a_different_route(self) -> None:
        size = physical_size(self.paper)
        self.preference.write({"width": size[0] + 100, "height": size[1] + 100})
        self.assertEqual((self.preference.width, self.preference.height), size)
        self.assertEqual(self.service._resolve_printer(self.alias), self.printers[0])

    def test_stale_offline_and_wrong_paper_refuse_before_any_submission(self) -> None:
        for printer in [
            {**self.live_printer, "state": "offline"},
            {**self.live_printer, "computer": {"state": "disconnected"}},
            {**self.live_printer, "capabilities": None},
        ]:
            self.cr.postcommit.data.pop("printnode_direct_print.printers", None)
            self.client.printer.return_value = printer
            with self.assertRaises(UserError):
                self._prepare()
        self.client.printer.side_effect = transport.Rejected()
        self.cr.postcommit.data.pop("printnode_direct_print.printers", None)
        with self.assertRaises(UserError):
            self._prepare()
        self.client.submit.assert_not_called()
        self.assertNotIn(routing.BATCH_KEY, self.cr.postcommit.data)

    def test_closest_paper_is_bounded_and_exact_match_wins(self) -> None:
        width, height = physical_size(self.paper)
        tolerance = transport.PAPER_TOLERANCE_TENTHS_MM
        printer = {
            **self.live_printer,
            "capabilities": {
                "papers": {
                    "near": [width + tolerance, height],
                    "exact": [height, width],
                }
            },
        }
        self.assertEqual(self.service._matching_paper(printer, self.paper), "exact")
        del printer["capabilities"]["papers"]["exact"]
        self.assertEqual(self.service._matching_paper(printer, self.paper), "near")
        printer["capabilities"]["papers"]["near"][0] += 1
        with self.assertRaises(UserError):
            self.service._matching_paper(printer, self.paper)

    def test_dimensionless_cups_stock_matches_its_report_size(self) -> None:
        stocks = (
            (101, 50, {"w288h144": [None, None], "custom_4x2in_4x2in": None}),
            (57, 32, {"w162h90": [None, None]}),
            (102, 57, {"w162h288": [None, None], "custom_shelf_2.25x4in": [None, None]}),
        )
        for width, height, paper_sizes in stocks:
            paper = self.env["report.paperformat"].create(
                {"name": "Thermal stock", "format": "custom", "page_width": width, "page_height": height}
            )
            for name, dimensions in paper_sizes.items():
                with self.subTest(name=name):
                    papers = {name: dimensions}
                    printer = {**self.live_printer, "capabilities": {"papers": papers}}
                    self.assertEqual(self.service._matching_paper(printer, paper), name)
                    with self.assertRaises(UserError):
                        self.service._matching_paper(printer, self.letter)
                    papers["measured-paper"] = [(height - 1) * 10, (width - 1) * 10]
                    self.assertEqual(self.service._matching_paper(printer, paper), "measured-paper")

            known_name = next(iter(paper_sizes))
            for papers in [
                {known_name: [2100, 2970]},
                {known_name: [2100, None]},
                {"unknown": [None, None]},
                {"custom_4x2in_100x25mm": [None, None]},
            ]:
                with self.subTest(papers=papers), self.assertRaises(UserError):
                    self.service._matching_paper({**self.live_printer, "capabilities": {"papers": papers}}, paper)

    def test_equally_close_cups_papers_follow_printed_orientation(self) -> None:
        printer = {
            **self.live_printer,
            "capabilities": {"papers": {"w144h288": [None, None], "w288h144": [None, None]}},
        }
        cases = ((101, 50, "w288h144"), (50, 101, "w144h288"))
        formats = self.env["report.paperformat"].create(
            [
                {"name": expected, "format": "custom", "page_width": width, "page_height": height, "orientation": "Portrait"}
                for width, height, expected in cases
            ]
        )
        for paper, (width, height, expected) in zip(formats, cases, strict=True):
            with self.subTest(width=width, height=height):
                self.assertEqual(self.service._matching_paper(printer, paper), expected)

    def test_raw_without_paper_capabilities_preserves_payload_and_own_quantities(self) -> None:
        self.client.printer.return_value = {**self.live_printer, "capabilities": None}
        payload = b"^XA^PQ7^XZ"
        result = self.service._prepare_print(payload, self.alias, content_type="raw", title="Raw")
        job = self.cr.postcommit.data[routing.BATCH_KEY][0]
        self.assertEqual(result["state"], "prepared")
        self.assertEqual(job.content, payload)
        self.assertEqual(job.quantity, 1)
        self.assertIsNone(job.paper)
        with self.assertRaises(UserError):
            self.service._prepare_print(payload, self.paper, content_type="raw", title="Raw", quantity=2)
        with self.assertRaises(UserError):
            self.service._prepare_print(b"%PDF-fixture", self.paper, content_type="raw", title="Wrong transport")

    def test_one_frozen_batch_waits_until_callback_and_cannot_claim_sent(self) -> None:
        result = self._prepare(quantity=2)
        self._prepare()
        self.assertEqual(result["state"], "prepared")
        self.assertNotIn("job_id", result)
        self.client.submit.assert_not_called()
        self.assertEqual(len(self.cr.postcommit), 1)
        self.client.printer.assert_called_once()
        jobs = self.cr.postcommit.data[routing.BATCH_KEY]
        self.preference.write({"printer_id": self.printers[1].id})
        self.assertEqual(jobs[0].printer_id, self.printers[0].external_id)
        self.assertEqual(jobs[0].quantity, 2)
        with (
            patch.object(routing, "notify_results") as notify,
            patch.object(routing, "take_committed_batch", return_value=jobs),
        ):
            self.cr.postcommit.run()
        self.assertEqual(self.client.submit.call_count, 2)
        self.assertEqual([entry[1] for entry in notify.call_args.args[2]], ["accepted", "accepted"])

    @mute_logger("odoo.addons.printnode_direct_print.models.routing", "odoo.addons.printnode_direct_print.transport")
    def test_failed_delivery_and_failed_notification_never_block_later_callbacks(self) -> None:
        self._prepare()
        self.client.submit.side_effect = transport.Unconfirmed()
        later = Mock()
        self.cr.postcommit.add(later)
        with (
            patch.object(routing, "notify_results", side_effect=RuntimeError("fixture notification failure")) as notify,
            patch.object(routing, "take_committed_batch", side_effect=lambda _registry, jobs: jobs),
        ):
            self.cr.postcommit.run()
        self.assertEqual(notify.call_args.args[2][0][1], "unconfirmed")
        later.assert_called_once()

    def test_nonhuman_and_portal_actors_refuse_even_with_sudo(self) -> None:
        for service in [
            self.service.with_user(1),
            self.service.with_context(cron_id=1),
            self.service.with_user(self.env.ref("base.public_user")),
        ]:
            with self.assertRaises(AccessError):
                service.sudo()._resolve_printer(self.paper)
        self.assertEqual(self.service.sudo()._resolve_printer(self.paper), self.printers[0])

    def test_report_and_python_route_share_actor_size_and_pdf_options(self) -> None:
        report = self.report.with_user(self.people[0])
        with patch.object(type(report), "_render_qweb_pdf", return_value=(b"%PDF-fixture", "pdf")) as render:
            result = report.printnode_print([self.people[0].partner_id.id])
        self.assertEqual(result["state"], "prepared")
        job = self.cr.postcommit.data[routing.BATCH_KEY][0]
        self.assertEqual(job.printer_id, self.service._resolve_printer(self.alias).external_id)
        self.assertEqual(job.content_type, "pdf")
        self.assertEqual(job.paper, "fixture-paper")
        self.assertEqual(render.call_args.kwargs["res_ids"], [self.people[0].partner_id.id])
        self.assertEqual(report.report_action([self.people[0].partner_id.id], config=False)["id"], report.id)

    def test_report_access_optin_data_and_company_are_checked_before_render(self) -> None:
        report = self.report.with_user(self.people[0])
        with patch.object(type(report), "_render_qweb_pdf") as render:
            with self.assertRaises(UserError):
                report.printnode_print([])
            self.report.printnode_direct = False
            with self.assertRaises(UserError) as error:
                self.report.with_user(self.admin).printnode_print([self.people[0].partner_id.id])
            self.assertIs(type(error.exception), UserError)
            self.report.printnode_direct = True
            self.report.group_ids = [Command.link(self.env.ref("base.group_system").id)]
            with self.assertRaises(AccessError):
                report.printnode_print([])
            self.report.group_ids = [Command.clear()]
            with self.assertRaises(UserError):
                report.printnode_print([], {"unapproved": True})
            with self.assertRaises(AccessError):
                report.with_context(allowed_company_ids=[self.env["res.company"].create({"name": "Forbidden"}).id]).printnode_print(
                    []
                )
            self.env["ir.access"].create(
                {
                    "name": "Fixture partner restriction",
                    "model_id": self.env["ir.model"]._get("res.partner").id,
                    "operation": "r",
                    "domain": "[('id', '=', user.partner_id.id)]",
                }
            )
            with self.assertRaises(AccessError):
                report.printnode_print([self.people[1].partner_id.id])
            render.assert_not_called()
        self.client.submit.assert_not_called()

    def test_validated_wizard_data_and_clean_action_metadata_survive(self) -> None:
        report = self.report.with_user(self.people[0]).with_context(active_model="wrong", active_ids=[99999], arbitrary="discard")
        data = {"partner_ids": [self.people[0].partner_id.id]}

        def validate_data(bound_report: "odoo.model.ir_actions_report", values: dict) -> dict:
            bound_report.env["res.partner"].browse(values["partner_ids"]).check_access("read")
            return values

        self.env["ir.access"].create(
            {
                "name": "Wizard target restriction",
                "model_id": self.env["ir.model"]._get("res.partner").id,
                "operation": "r",
                "domain": "[('id', '=', user.partner_id.id)]",
            }
        )
        with (
            patch.object(type(report), "_printnode_validate_data", new=validate_data),
            patch.object(type(report), "_render_qweb_pdf", return_value=(b"%PDF-fixture", "pdf")) as render,
        ):
            authorized, record_ids, preserved = report._authorized_print([99999], data)
            self.assertEqual(report._prepare_report_print(None, data)["state"], "prepared")
            self.assertIsNone(render.call_args.kwargs["res_ids"])
            self.assertEqual(render.call_args.kwargs["data"], data)
            with self.assertRaises(AccessError):
                report.printnode_print(None, {"partner_ids": [self.people[1].partner_id.id]})
            self.assertEqual(render.call_count, 1)
        self.assertEqual(preserved, data)
        self.assertIsNone(record_ids)
        self.assertEqual(authorized.env.context["active_ids"], [])
        self.assertEqual(authorized.env.context["active_model"], report.model)
        self.assertNotIn("arbitrary", authorized.env.context)

    def _use_native_template(self) -> None:
        self.env["ir.config_parameter"].sudo().set_str("report.url", HttpCase.base_url())
        view = self.env["ir.ui.view"].create(
            {
                "name": "Print fixture",
                "type": "qweb",
                "arch": '<html><head><meta charset="utf-8"/></head><body><main><div class="page"><t t-foreach="docs" t-as="doc"><span t-out="doc.name"/></t></div></main></body></html>',
            }
        )
        self.env["ir.model.data"].create(
            {
                "module": "printnode_direct_print",
                "name": "fixture_report_template",
                "model": "ir.ui.view",
                "res_id": view.id,
            }
        )
        self.report.report_name = "printnode_direct_print.fixture_report_template"

    def _print_native(self) -> transport.PreparedPrint:
        report = self.report.with_user(self.people[0]).with_context(force_report_rendering=True)
        self.assertEqual(report.printnode_print([self.people[0].partner_id.id])["state"], "prepared")
        return self.cr.postcommit.data[routing.BATCH_KEY][-1]

    def _download_native(self) -> bytes:
        report = self.report.with_user(self.people[0]).with_context(force_report_rendering=True)
        return report._render_qweb_pdf(report, res_ids=[self.people[0].partner_id.id])[0]

    def test_native_pdf_rendering_prepares_label_and_named_letter(self) -> None:
        self._use_native_template()
        self.env["printnode.preference"].with_user(self.people[0]).create(
            {
                "paperformat_id": self.letter.id,
                "printer_id": self.printers[0].id,
            }
        )
        self.client.printer.return_value = {
            **self.live_printer,
            "capabilities": {"papers": {"label": physical_size(self.paper), "letter": physical_size(self.letter)}},
        }
        with self.allow_pdf_render():
            for paper in (self.paper, self.letter):
                self.report.paperformat_id = paper
                size = physical_size(paper)
                result = (
                    self.report.with_user(self.people[0])
                    .with_context(force_report_rendering=True)
                    .printnode_print([self.people[0].partner_id.id])
                )
                self.assertEqual(result["state"], "prepared")
                job = self.cr.postcommit.data[routing.BATCH_KEY][-1]
                page = PdfReader(BytesIO(job.content)).pages[0]
                actual = sorted((float(page.mediabox.width) * 25.4 / 72, float(page.mediabox.height) * 25.4 / 72))
                for measured, expected in zip(actual, size, strict=True):
                    self.assertAlmostEqual(measured, expected / 10, delta=0.5)
        self.client.submit.assert_not_called()

    def test_without_printer_settings_print_and_download_keep_todays_pdf(self) -> None:
        self._use_native_template()
        with self.allow_pdf_render():
            download = PdfReader(BytesIO(self._download_native())).pages
            printed = PdfReader(BytesIO(self._print_native().content)).pages
            self._set_driver_settings("w71h142")
            download_with_settings = PdfReader(BytesIO(self._download_native())).pages
        for pages in (printed, download_with_settings):
            self.assertEqual(
                [(page.mediabox, page.get_contents().get_data()) for page in pages],
                [(page.mediabox, page.get_contents().get_data()) for page in download],
            )

    def test_printer_settings_print_on_the_driver_paper_turned_without_scaling(self) -> None:
        self._use_native_template()
        with self.allow_pdf_render():
            download = PdfReader(BytesIO(self._download_native())).pages[0]
        label_is_wide = download.mediabox.width > download.mediabox.height
        driver_paper, driver_size = ("w71h142", (71, 142)) if label_is_wide else ("w142h71", (142, 71))
        self._set_driver_settings(driver_paper)
        self.client.printer.return_value = {
            **self.live_printer,
            "capabilities": {"papers": {driver_paper: [None, None], "fixture-paper": physical_size(self.paper)}},
        }
        with self.allow_pdf_render():
            job = self._print_native()
        (page,) = PdfReader(BytesIO(job.content)).pages
        self.assertEqual(job.paper, driver_paper)
        self.assertEqual((float(page.mediabox.width), float(page.mediabox.height)), driver_size)
        placement = next(
            operands for operands, operator in ContentStream(page.get_contents(), page.pdf).operations if operator == b"cm"
        )
        self.assertEqual([round(float(value), 6) for value in placement[:4]], [0, -1, 1, 0])
        self.client.printer.return_value = {
            **self.live_printer,
            "capabilities": {"papers": {"fixture-paper": physical_size(self.paper)}},
        }
        self.cr.postcommit.data.clear()
        with self.allow_pdf_render(), self.assertRaises(UserError):
            self._print_native()
        self.assertNotIn(routing.BATCH_KEY, self.cr.postcommit.data)
        self.client.submit.assert_not_called()

    def _set_driver_settings(self, driver_paper: str) -> None:
        self.printers[0].write({"printer_dpi": ZEBRA_DPI, "paper_ids": [Command.create({"name": driver_paper})]})

    def _print_fixture_bytes(self) -> tuple[transport.PreparedPrint, Mock]:
        report = self.report.with_user(self.people[0])
        self.cr.postcommit.data.clear()
        with patch.object(type(report), "_render_qweb_pdf", return_value=(b"%PDF-fixture", "pdf")) as render:
            report.printnode_print([self.people[0].partner_id.id])
        return self.cr.postcommit.data[routing.BATCH_KEY][-1], render

    def test_printer_settings_skip_other_routed_printers_and_saved_attachments(self) -> None:
        self._set_driver_settings("w71h142")
        with patch.object(type(self.service), "_resolve_printer", Mock(return_value=self.printers[1])):
            routed_elsewhere = self._print_fixture_bytes()
        self.report.attachment = "'saved.pdf'"
        saved_attachment = self._print_fixture_bytes()
        for job, render in (routed_elsewhere, saved_attachment):
            self.assertEqual((job.content, job.paper), (b"%PDF-fixture", "fixture-paper"))
            self.assertNotIn("printnode_dpi", render.call_args.args[0].env.context)

    def test_driver_paper_placement_of_a_rotated_page_needs_no_deprecated_pypdf_call(self) -> None:
        drawn = BytesIO()
        label = canvas.Canvas(drawn, pagesize=(71, 142))
        label.rect(0, 0, 12, 12, fill=1)
        label.save()
        source = PdfWriter(clone_from=drawn)
        source.pages[0].rotate(90)
        content = BytesIO()
        source.write(content)
        with warnings.catch_warnings():
            warnings.simplefilter("error", DeprecationWarning)
            placed = pdf_on_driver_paper(content.getvalue(), 142, 71, ZEBRA_DPI)
        (page,) = PdfReader(BytesIO(placed)).pages
        self.assertEqual((float(page.mediabox.width), float(page.mediabox.height), page.rotation), (142, 71, 0))

    def test_driver_paper_placement_keeps_the_label_on_whole_printer_dots(self) -> None:
        dot = 72 / ZEBRA_DPI
        for width, height, paper_width, paper_length in ((289.13, 161.57, 162, 288), (161.57, 289.13, 162, 288)):
            with self.subTest(width=width, height=height):
                placement = placement_on_paper(width, height, paper_width, paper_length, ZEBRA_DPI)
                corners = [placement.apply_on(point) for point in ((0, 0), (0, height), (width, 0), (width, height))]
                left = min(x for x, _y in corners)
                top = paper_length - max(y for _x, y in corners)
                placed = (max(x for x, _y in corners) - left, paper_length - top - min(y for _x, y in corners))
                self.assertEqual(sorted(round(length, 6) for length in placed), sorted((round(width, 6), round(height, 6))))
                self.assertEqual(placed[0] > placed[1], paper_width > paper_length)
                label_top_left = placement.apply_on((0, height))
                for offset in (label_top_left[0], paper_length - label_top_left[1]):
                    self.assertAlmostEqual(offset / dot, round(offset / dot), places=6)
                self.assertLessEqual(abs(left - (paper_width - placed[0]) / 2), dot)
                self.assertLessEqual(abs(top - (paper_length - placed[1]) / 2), dot)

    def test_printer_settings_need_a_dpi_a_driver_paper_name_and_one_paper_per_size(self) -> None:
        printer = self.printers[0]
        self._set_driver_settings("w142h71")
        self.assertEqual(printer.paper_ids.size_label, "50.1 mm across × 25.0 mm along the feed")
        self.assertEqual(printer._driver_paper_for(physical_size(self.paper)), "w142h71")
        self.assertIsNone(printer._driver_paper_for(physical_size(self.letter)))
        printer.paper_ids = [Command.create({"name": "w140h71"})]
        self.assertEqual(printer._driver_paper_for(physical_size(self.paper)), "w142h71")
        with self.assertRaises(ValidationError), self.cr.savepoint():
            self.env["printnode.printer.paper"].create({"printer_id": printer.id, "name": "Letter"})
        with self.assertRaises(IntegrityError), mute_logger("odoo.sql_db"), self.cr.savepoint():
            self.env["printnode.printer.paper"].create({"printer_id": printer.id, "name": "w71h142"}).flush_recordset()
        with self.assertRaises(IntegrityError), mute_logger("odoo.sql_db"), self.cr.savepoint():
            printer.printer_dpi = -1
            printer.flush_recordset()
        printer.printer_dpi = 0
        self.assertIsNone(printer._driver_paper_for(physical_size(self.paper)))
        with self.assertRaises(AccessError):
            printer.with_user(self.people[0]).printer_dpi = ZEBRA_DPI

    def test_native_notification_preserves_mixed_results_in_one_warning(self) -> None:
        self._prepare()
        job = self.cr.postcommit.data[routing.BATCH_KEY][0]
        results = [
            transport.PrintOutcome(job, "accepted", 73),
            transport.PrintOutcome(replace(job, title="Rejected fixture"), "unsent"),
            transport.PrintOutcome(replace(job, title="Unknown fixture"), "unconfirmed"),
        ]
        with patch.object(type(self.env["bus.bus"]), "_sendone") as send:
            routing.notify_results(self.registry, self.admin.id, results)
        message = send.call_args.args[2]
        self.assertEqual(send.call_args.args[0], self.admin)
        self.assertEqual(message["type"], "warning")
        self.assertTrue(message["sticky"])
        for prepared, _status, _job_id in results:
            self.assertIn(prepared.title, message["message"])
        routing.notify_results(self.registry, self.admin.id, results)
        with self.registry.cursor() as cursor:
            env = api.Environment(cursor, self.admin.id, {})
            channel = json_dump(channel_with_db(cursor.dbname, env.user))
            row = env["bus.bus"].sudo().search([("channel", "=", channel)], order="id desc", limit=1)
            self.assertEqual(json.loads(row.message)["payload"], message)
            row.unlink()
            cursor.commit()

    def test_record_requests_preserve_duplicates_without_inheriting_opener_ids(self) -> None:
        report = self.report.with_user(self.people[0]).with_context(active_model="stock.picking", active_ids=[99999])
        selected = [self.people[0].partner_id.id] * 2
        with patch.object(type(report), "_render_qweb_pdf", return_value=(b"%PDF-fixture", "pdf")) as render:
            report.printnode_print(selected)
            self.assertEqual(render.call_args.kwargs["res_ids"], selected)
            with self.assertRaises(UserError):
                report.printnode_print(None)
            self.assertEqual(render.call_count, 1)

    @mute_logger("odoo.addons.printnode_direct_print.models.routing")
    def test_callback_failure_claims_only_verified_committed_jobs(self) -> None:
        self._prepare()
        kept = self.cr.postcommit.data[routing.BATCH_KEY][0]
        discarded = replace(kept, title="Discarded fixture")
        with (
            patch.object(routing, "take_committed_batch", return_value=[kept]),
            patch.object(type(self.service), "_client", side_effect=UserError("fixture unavailable")),
            patch.object(routing, "notify_results") as notify,
        ):
            routing.dispatch_batch(self.registry, [kept, discarded])
        self.assertEqual([result.job for result in notify.call_args.args[2]], [kept])
        self.assertEqual(notify.call_args.args[2][0].state, "unsent")
        with (
            patch.object(routing, "take_committed_batch", side_effect=RuntimeError("fixture read failure")),
            patch.object(routing, "notify_results") as notify,
        ):
            routing.dispatch_batch(self.registry, [kept, discarded])
            notify.assert_not_called()
        self.client.submit.assert_not_called()

    def test_native_commit_dispatches_and_rollback_discards_prior_attempt(self) -> None:
        with self.registry.cursor() as cursor:
            env = api.Environment(cursor, self.admin.id, {})
            paper = env["report.paperformat"].create(
                {"name": "Commit fixture", "format": "custom", "page_width": 57, "page_height": 31}
            )
            printer = env["printnode.printer"].sudo().create({"name": "Commit printer", "external_id": 12345})
            env["printnode.preference"].create({"paperformat_id": paper.id, "printer_id": printer.id})
            service = env["printnode.routing"]
            service._prepare_print(b"raw", paper, content_type="raw", title="Rolled back")
            cursor.rollback()
            self.assertFalse(cursor.postcommit.data)
            self.client.submit.assert_not_called()
            paper = env["report.paperformat"].create(
                {"name": "Commit fixture", "format": "custom", "page_width": 57, "page_height": 31}
            )
            printer = env["printnode.printer"].sudo().create({"name": "Commit printer", "external_id": 12345})
            env["printnode.preference"].create({"paperformat_id": paper.id, "printer_id": printer.id})
            service._prepare_print(b"raw", paper, content_type="raw", title="Committed")
            with patch.object(routing, "notify_results"):
                cursor.commit()
            self.client.submit.assert_called_once()
            self.assertEqual(self.client.submit.call_args.args[0].title, "Committed")
            env["printnode.preference"].search([("printer_id", "=", printer.id)]).unlink()
            printer.sudo().unlink()
            paper.unlink()
            cursor.commit()

    def test_savepoint_rollback_discards_only_its_prints_before_commit(self) -> None:
        with self.registry.cursor() as cursor:
            env = api.Environment(cursor, self.admin.id, {})
            paper = env["report.paperformat"].create(
                {"name": "Savepoint fixture", "format": "custom", "page_width": 57, "page_height": 31}
            )
            printer = env["printnode.printer"].sudo().create({"name": "Savepoint printer", "external_id": 12346})
            env["printnode.preference"].create({"paperformat_id": paper.id, "printer_id": printer.id})
            service = env["printnode.routing"]
            service._prepare_print(b"raw", paper, content_type="raw", title="Kept")
            for flush in (False, True):
                with self.assertRaises(ValueError), cursor.savepoint(flush=flush):
                    service._prepare_print(b"raw", paper, content_type="raw", title="Discarded")
                    raise ValueError("fixture rollback")
            with patch.object(routing, "notify_results"):
                cursor.commit()
            self.assertEqual([call.args[0].title for call in self.client.submit.call_args_list], ["Kept"])
            env["printnode.preference"].search([("printer_id", "=", printer.id)]).unlink()
            printer.sudo().unlink()
            paper.unlink()
            cursor.commit()

    def test_onchange_requests_cannot_prepare_a_print(self) -> None:
        with patch.object(routing, "request", Mock(params={"method": "onchange"})), self.assertRaises(UserError):
            self._prepare()
        self.client.printer.assert_not_called()
        self.client.submit.assert_not_called()
