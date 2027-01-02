import os
from datetime import timedelta
from unittest.mock import patch

import odoo
from odoo import fields
from odoo.addons.mail_resend_inbound import resend_api
from odoo.addons.mail_resend_inbound.models import mail_resend_inbound
from odoo.addons.mail_resend_inbound.tests.fixtures.resend import LIVE_ENVIRONMENT, FakeResend, message
from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, mute_logger, new_test_user, tagged
from odoo.tools.binary import BinaryBytes

MODEL_LOGGER = "odoo.addons.mail_resend_inbound.models.mail_resend_inbound"
CLAIMS = "claims@inbox.example.com"


@tagged("post_install", "-at_install")
class TestDelivery(TransactionCase):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        domain = cls.env["mail.alias.domain"].create({"name": "inbox.example.com"})
        cls.alias = cls.env["mail.alias"].create(
            {"alias_name": "claims", "alias_domain_id": domain.id, "alias_model_id": cls.env["ir.model"]._get_id("res.partner")}
        )

    def setUp(self) -> None:
        super().setUp()
        self.resend = FakeResend()
        self.enterContext(patch.dict(os.environ, LIVE_ENVIRONMENT))
        self.enterContext(patch.object(resend_api.requests, "get", side_effect=self.resend.get))
        self.rows = self.env["mail.resend.inbound"]

    def _run(self, cron: str = "ir_cron_process_received") -> None:
        with self.enter_registry_test_mode():
            self.assertNotIsInstance(self.env.ref(f"mail_resend_inbound.{cron}").method_direct_trigger(), dict)
        self.env.invalidate_all()

    def _receive(self, resend_id: str, original: bytes, **details: object) -> "odoo.model.mail_resend_inbound":
        self.resend.receive(resend_id, original, **details)
        self.rows._add_missing([resend_id])
        return self.rows.search([("resend_id", "=", resend_id)])

    def _press_process(self, row: "odoo.model.mail_resend_inbound") -> None:
        with self.enter_registry_test_mode(), self.registry.cursor() as cursor:
            row.with_env(self.env(cr=cursor)).action_process()
        self.env.invalidate_all()

    def _sender(self) -> "odoo.model.res_partner":
        return self.env["res.partner"].search([("email_normalized", "=", "sam@sender.example.com")])

    def _alerts(self) -> "odoo.model.mail_activity":
        contact = self.env.company.partner_id
        activity_type = self.env.ref("mail_resend_inbound.mail_activity_type_attention")
        return self.env["mail.activity"].search(
            [("activity_type_id", "=", activity_type.id), ("res_model", "=", contact._name), ("res_id", "=", contact.id)]
        )

    def test_mail_to_an_alias_is_done_with_its_original_and_a_link(self) -> None:
        original = message(CLAIMS)
        row = self._receive("one", original, authentication={"spf": "pass", "dkim": "gray", "dmarc": "fail"})
        self._run()
        self.assertEqual((row.state, row.name, row.original.content), ("done", "Made-up claim", original))
        self.assertEqual(row.result, self._sender())
        self.assertEqual((row.spf, row.dkim, row.dmarc), ("pass", "gray", "fail"))

    def test_forwarded_mail_follows_the_alias_without_showing_other_envelope_addresses(self) -> None:
        private = "private@elsewhere.example.com"
        row = self._receive("one", message("desk@school.example.com"), received_for=[CLAIMS, private], bcc=[private])
        self._run()
        self.assertEqual(row.state, "done")
        self.assertNotIn(private, self._sender().message_ids.mapped("incoming_email_to"))
        self.assertNotIn(private, str(self._sender().message_ids.partner_ids.mapped("email")))

    def test_mail_to_no_address_raises_one_alert_and_can_be_tried_again(self) -> None:
        first = self._receive("one", message("nobody@inbox.example.com"))
        second = self._receive("two", message("nobody@inbox.example.com"))
        with mute_logger(MODEL_LOGGER):
            self._run()
        self.assertEqual((first + second).mapped("state"), ["no_address", "no_address"])
        self.assertEqual(len(self._alerts()), 1)

        self._receive("three", message("nobody@inbox.example.com"))
        with mute_logger(MODEL_LOGGER):
            self._run()
        self.assertEqual(len(self._alerts()), 1)
        self._alerts().action_done()
        self._run()
        self.assertEqual(len(self._alerts()), 1)
        self._alerts().action_done()
        self._run()
        self.assertFalse(self._alerts())
        self._press_process(second)
        with mute_logger(MODEL_LOGGER):
            self._run()
        self.assertEqual(len(self._alerts()), 1)

        self.alias.copy({"alias_name": "nobody"})
        self.resend.calls.clear()
        self.env.ref("mail_resend_inbound.ir_cron_process_received").active = False
        self._press_process(first)
        self.assertEqual((first.state, second.state), ("done", "no_address"))
        self.assertFalse(self.resend.calls)
        self._press_process(first)
        self.assertEqual(first.state, "done")

    def test_a_reply_lands_on_the_record_it_answers_without_an_alias(self) -> None:
        record = self.env["res.partner"].create({"name": "Made-up record"})
        sent = record.message_post(body="Made-up question", message_type="comment")
        reply = self._receive("one", message("replies@inbox.example.com", references=sent.message_id))
        self._run()
        self.assertEqual((reply.state, reply.result), ("done", record))
        self.assertEqual(record.message_ids[0].parent_id, sent)
        self.assertFalse(self._sender())

    def test_a_reply_to_an_unknown_message_creates_nothing(self) -> None:
        row = self._receive("one", message("replies@inbox.example.com", references="<unknown@elsewhere.example.com>"))
        with mute_logger(MODEL_LOGGER):
            self._run()
        self.assertEqual((row.state, bool(row.result)), ("no_address", False))
        self.assertFalse(self._sender())

    def test_a_message_odoo_drops_quietly_is_not_done(self) -> None:
        self._receive("one", message(CLAIMS, message_id="<same@sender.example.com>"))
        repeat = self._receive("two", message(CLAIMS, message_id="<same@sender.example.com>"))
        self._run()
        self.assertEqual((repeat.state, bool(repeat.result)), ("rejected", False))
        self.assertEqual(len(self._alerts()), 1)

    def test_an_allowed_sender_can_send_a_burst(self) -> None:
        self.env["mail.gateway.allowed"].create({"email": "sam@sender.example.com"})
        for number in range(60):
            self._receive(f"burst-{number}", message(CLAIMS))
        self._run()
        self.assertEqual(set(self.rows.search([]).mapped("state")), {"done"})
        self.assertEqual(len(self._sender()), 60)

    def test_one_email_keeps_all_of_110_files(self) -> None:
        row = self._receive("one", message(CLAIMS, attachments=110))
        self._run()
        self.assertEqual(row.state, "done")
        self.assertEqual(len(self._sender().message_ids.attachment_ids), 110)

    def test_a_failed_fetch_is_tried_again_without_stopping_the_others(self) -> None:
        late = self._receive("late", message(CLAIMS))
        prompt = self._receive("prompt", message(CLAIMS))
        self.resend.unavailable.add("https://files.example.com/late")
        with mute_logger(MODEL_LOGGER):
            self._run()
        self.assertEqual((late.state, late.tries, bool(late.original), prompt.state), ("waiting", 1, False, "done"))

        self.resend.unavailable.clear()
        self._run()
        self.assertEqual(late.state, "waiting")
        late.next_try = fields.Datetime.now() - timedelta(seconds=1)
        self._run()
        self.assertEqual(late.state, "done")

    def test_a_message_that_keeps_failing_ends_as_failed_with_an_alert(self) -> None:
        row = self._receive("one", message(CLAIMS))
        self.resend.unavailable.add("https://files.example.com/one")
        for _attempt in range(mail_resend_inbound.TRY_LIMIT):
            row.next_try = False
            with mute_logger(MODEL_LOGGER):
                self._run()
        self.assertEqual((row.state, row.tries), ("failed", mail_resend_inbound.TRY_LIMIT))
        self.assertEqual(len(self._alerts()), 1)

    def test_a_message_that_kept_killing_the_job_ends_as_failed(self) -> None:
        row = self._receive("one", message(CLAIMS))
        row.tries = mail_resend_inbound.TRY_LIMIT
        self._run()
        self.assertEqual(row.state, "failed")
        self.assertFalse(self.resend.calls)

    def test_retries_do_not_bounce_the_sender_again(self) -> None:
        self.alias.alias_defaults = "{'type': 'not-a-contact-type'}"
        row = self._receive("one", message(CLAIMS))
        with patch.object(self.registry["mail.thread"], "_routing_create_bounce_email") as bounce:
            for _attempt in range(3):
                row.next_try = False
                with mute_logger(MODEL_LOGGER, "odoo.addons.mail.models.mail_thread"):
                    self._run()
            self.assertEqual((row.state, row.tries, bounce.call_count), ("waiting", 3, 1))
            self._press_process(row)
            with mute_logger(MODEL_LOGGER, "odoo.addons.mail.models.mail_thread"):
                self._run()
        self.assertEqual(bounce.call_count, 2)

    def test_catch_up_adds_what_the_webhook_missed(self) -> None:
        self._receive("known", message(CLAIMS))
        self.resend.receive("missed", message(CLAIMS))
        with patch.object(resend_api, "PAGE_SIZE", 1):
            self._run("ir_cron_catch_up")
        self.assertEqual(sorted(self.rows.search([]).mapped("resend_id")), ["known", "missed"])

    def test_catch_up_keeps_its_mark_when_a_page_fails(self) -> None:
        parameters = self.env["ir.config_parameter"]
        parameters.set_str(mail_resend_inbound.CATCH_UP_MARK, "2026-01-10 07:00:00")
        self.resend.receive("first", message(CLAIMS))
        self.resend.receive("second", message(CLAIMS))
        self.resend.unavailable.add("page 1")
        with patch.object(resend_api, "PAGE_SIZE", 1), mute_logger(MODEL_LOGGER):
            self._run("ir_cron_catch_up")
        self.assertEqual(self.resend.calls[0][1]["start_date"], "2026-01-08T07:00:00Z")
        self.assertEqual(parameters.get_str(mail_resend_inbound.CATCH_UP_MARK), "2026-01-10 07:00:00")
        self.assertEqual(len(self._alerts()), 1)

        self.resend.unavailable.clear()
        self._alerts().action_done()
        self._run("ir_cron_catch_up")
        self.assertEqual(len(self._alerts()), 1)
        self.assertGreater(parameters.get_str(mail_resend_inbound.CATCH_UP_MARK), "2026-01-10 07:00:00")
        self.assertEqual(sorted(self.rows.search([]).mapped("resend_id")), ["first", "second"])

    def test_the_api_key_alone_lists_and_fetches(self) -> None:
        self.resend.receive("one", message(CLAIMS))
        with patch.dict(os.environ, {resend_api.WEBHOOK_SIGNING_VARIABLE: ""}):
            self._run("ir_cron_catch_up")
            self._run()
        self.assertEqual(self.rows.search([("resend_id", "=", "one")]).state, "done")

    def test_repeated_catch_ups_that_keep_failing_raise_one_reminder(self) -> None:
        self.resend.unavailable.add("page 0")
        with mute_logger(MODEL_LOGGER):
            for _run in range(3):
                self._run("ir_cron_catch_up")
        self.assertEqual(len(self._alerts()), 1)

    def test_outside_production_only_uploads_are_processed(self) -> None:
        fetched = self._receive("one", message(CLAIMS))
        upload = self.rows.create([{"original": BinaryBytes(message(CLAIMS))}])
        for change in ({"PLATFORM_INSTANCE": "testing"}, {resend_api.API_KEY_VARIABLE: ""}):
            with patch.dict(os.environ, change):
                self._run()
                self._run("ir_cron_catch_up")
        self.assertEqual((upload.state, fetched.state, fetched.tries), ("done", "waiting", 0))
        self.assertFalse(self.resend.calls)
        with patch.dict(os.environ, {"PLATFORM_INSTANCE": "testing"}), self.assertRaises(UserError):
            self._press_process(fetched)

    def test_a_neutralized_database_does_not_talk_to_resend(self) -> None:
        self.env["ir.config_parameter"].set_bool("database.is_neutralized", value=True)
        row = self._receive("one", message(CLAIMS))
        self._run()
        self._run("ir_cron_catch_up")
        self.assertEqual(row.state, "waiting")
        self.assertFalse(self.resend.calls)

    def test_a_production_database_that_lost_its_key_raises_an_alert(self) -> None:
        self.env["ir.config_parameter"].set_str(mail_resend_inbound.CATCH_UP_MARK, "2026-01-10 07:00:00")
        with patch.dict(os.environ, {resend_api.API_KEY_VARIABLE: ""}):
            self._run("ir_cron_catch_up")
        self.assertEqual(len(self._alerts()), 1)
        self.assertFalse(self.resend.calls)

    def test_mail_that_nothing_is_working_on_raises_an_alert(self) -> None:
        row = self._receive("one", message(CLAIMS))
        self.env.flush_all()
        self.env.cr.execute("UPDATE mail_resend_inbound SET write_date = write_date - interval '4 days' WHERE id = %s", [row.id])
        self._run("ir_cron_catch_up")
        self.assertEqual(len(self._alerts()), 1)

    def test_an_alert_that_cannot_be_raised_is_raised_on_the_next_run(self) -> None:
        stuck = self._receive("one", message("nobody@inbox.example.com"))
        following = self._receive("two", message(CLAIMS))
        with patch.object(self.registry["mail.resend.inbound"], "_raise_alert", side_effect=ValueError), mute_logger(MODEL_LOGGER):
            self._run()
        self.assertEqual((stuck.state, following.state, len(self._alerts())), ("no_address", "done", 0))
        self._run()
        self.assertEqual(len(self._alerts()), 1)

    def test_an_alert_held_by_a_non_administrator_does_not_silence_new_ones(self) -> None:
        employee = new_test_user(self.env, login="resend_former_administrator", groups="base.group_user")
        self._receive("one", message("nobody@inbox.example.com"))
        with mute_logger(MODEL_LOGGER):
            self._run()
        self._alerts().user_id = employee
        self._receive("two", message("nobody@inbox.example.com"))
        with mute_logger(MODEL_LOGGER):
            self._run()
        self.assertEqual(len(self._alerts()), 2)

    def test_only_administrators_read_received_email(self) -> None:
        row = self._receive("one", message(CLAIMS))
        employee = new_test_user(self.env, login="resend_employee", groups="base.group_user")
        with self.assertRaises(AccessError):
            row.with_user(employee).check_access("read")
