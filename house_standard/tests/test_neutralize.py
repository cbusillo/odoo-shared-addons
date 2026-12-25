from typing import LiteralString, cast

from odoo import Command
from odoo.modules.neutralize import get_neutralization_queries
from odoo.tests import Form, TransactionCase, tagged


@tagged("-at_install", "post_install")
class TestHouseNeutralize(TransactionCase):
    def _neutralize(self) -> None:
        self.env.flush_all()
        for query in get_neutralization_queries(["house_standard"]):
            self.env.cr.execute(cast(LiteralString, query))
        self.env.invalidate_all(flush=False)

    def test_neutralize_preserves_chat_and_stops_ringing(self) -> None:
        guest = self.env["mail.guest"].create({"name": "Fixture Guest"})
        channel = self.env["discuss.channel"].create(
            {
                "name": "Fixture Channel",
                "channel_member_ids": [
                    Command.create({"partner_id": self.env.user.partner_id.id}),
                    Command.create({"guest_id": guest.id}),
                ],
            }
        )
        caller = channel.channel_member_ids.filtered("partner_id")
        invitee = channel.channel_member_ids.filtered("guest_id")
        call = self.env["discuss.channel.rtc.session"].create({"channel_member_id": caller.id})
        invitee.rtc_inviting_session_id = call
        channel.write({"sfu_channel_uuid": "fixture-call", "sfu_server_url": "https://source.example.test"})
        message = channel.message_post(body="Fixture Message", attachments=[("fixture.txt", b"Fixture attachment")])
        attachment = message.attachment_ids

        for _ in range(2):
            self._neutralize()
            self.assertFalse(call.exists())
            self.assertFalse(invitee.rtc_inviting_session_id)
            self.assertCountEqual(channel.channel_member_ids.ids, (caller | invitee).ids)
            self.assertFalse(channel.sfu_channel_uuid)
            self.assertFalse(channel.sfu_server_url)
            self.assertEqual(message.res_id, channel.id)
            self.assertIn("Fixture Message", message.body)
            self.assertEqual(message.attachment_ids, attachment)
            self.assertEqual(attachment.raw.content, b"Fixture attachment")

    def test_neutralize_removes_passkeys(self) -> None:
        if "auth.passkey.key" not in self.env:
            self.skipTest("auth_passkey is not installed")
        key = self.env["auth.passkey.key"].create({"name": "Fixture Key", "credential_identifier": "fixture-key"})
        self.env.cr.execute("UPDATE auth_passkey_key SET public_key = %s WHERE id = %s", ("fixture-public-key", key.id))

        for _ in range(2):
            self._neutralize()
            self.assertFalse(key.exists())

    def test_neutralize_removes_unfinished_totp_setup(self) -> None:
        if "auth_totp.wizard" not in self.env:
            self.skipTest("auth_totp is not installed")
        wizard = self.env["auth_totp.wizard"].create({"user_id": self.env.user.id, "secret": "JBSWY3DPEHPK3PXP"})

        for _ in range(2):
            self._neutralize()
            self.assertFalse(wizard.exists())

    # noinspection PyUnresolvedReferences
    def test_neutralize_preserves_audit_history(self) -> None:
        if "auditlog.http.session" not in self.env:
            self.skipTest("auditlog is not installed")
        session = self.env["auditlog.http.session"].create({"name": "fixture-session", "user_id": self.env.user.id})
        request_log = self.env["auditlog.http.request"].create({"name": "/fixture", "http_session_id": session.id})
        entry = self.env["auditlog.log"].create(
            {
                "model_id": self.env["ir.model"]._get_id("res.partner"),
                "http_request_id": request_log.id,
                "http_session_id": session.id,
                "method": "write",
            }
        )
        line = self.env["auditlog.log.line"].create(
            {
                "log_id": entry.id,
                "field_id": self.env["ir.model.fields"]._get("res.partner", "name").id,
                "new_value_text": "Updated Fixture Partner",
            }
        )

        for _ in range(2):
            self._neutralize()
            self.assertFalse(session.exists())
            self.assertEqual(request_log.name, "/fixture")
            self.assertFalse(request_log.http_session_id)
            self.assertEqual(entry.http_request_id, request_log)
            self.assertFalse(entry.http_session_id)
            self.assertEqual(line.log_id, entry)
            self.assertEqual(line.new_value_text, "Updated Fixture Partner")

    # noinspection PyUnresolvedReferences
    def test_neutralize_preserves_leads(self) -> None:
        if "crm.lead" not in self.env:
            self.skipTest("crm is not installed")
        lead = self.env["crm.lead"].create({"name": "Fixture Lead"})

        for _ in range(2):
            self._neutralize()
            self.assertEqual(lead.name, "Fixture Lead")

    # noinspection PyUnresolvedReferences
    def test_neutralize_preserves_editable_meetings_and_attendees(self) -> None:
        if "calendar.event" not in self.env:
            self.skipTest("calendar is not installed")
        events = self.env["calendar.event"].with_context(dont_notify=True)
        event, custom_event, event_with_copied_link = events.create(
            [
                {
                    "name": "Fixture Meeting",
                    "start": "2030-01-01 10:00:00",
                    "stop": "2030-01-01 11:00:00",
                    "access_token": "fixture-event-token",
                    "videocall_location": "https://source.example.test/calendar/join_videocall/fixture-event-token",
                },
                {
                    "name": "Fixture Custom Meeting",
                    "start": "2030-01-01 11:00:00",
                    "stop": "2030-01-01 12:00:00",
                    "videocall_location": "https://meet.example.test/fixture",
                },
                {
                    "name": "Fixture Meeting with Copied Link",
                    "start": "2030-01-01 12:00:00",
                    "stop": "2030-01-01 13:00:00",
                },
            ]
        )
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE calendar_event SET access_token = NULL, videocall_location = %s WHERE id = %s",
            ("https://source.example.test/calendar/join_videocall/another-meeting-token", event_with_copied_link.id),
        )
        attendees = event.attendee_ids
        self.assertTrue(attendees)
        self.assertTrue(all(attendees.mapped("access_token")))
        self.assertTrue(event.access_token)
        self.assertTrue(event.videocall_location)

        for _ in range(2):
            self._neutralize()
            self.assertFalse(event.access_token)
            self.assertFalse(event.videocall_location)
            self.assertFalse(custom_event.access_token)
            self.assertEqual(custom_event.videocall_location, "https://meet.example.test/fixture")
            self.assertFalse(event_with_copied_link.videocall_location)
            self.assertEqual(event.attendee_ids, attendees)
            self.assertFalse(any(attendees.mapped("access_token")))
        with Form(event, view="calendar.view_calendar_event_form") as meeting:
            self.assertEqual(meeting.name, "Fixture Meeting")
            meeting.location = "Fixture Room"
        self.assertEqual(event.location, "Fixture Room")
        attendees.write({"state": "tentative"})
        self.assertTrue(all(state == "tentative" for state in attendees.mapped("state")))
        self.assertTrue(event._calendar_event_ensure_token())
        self.assertNotEqual(event.access_token, "fixture-event-token")
