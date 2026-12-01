from odoo import Command
from odoo.exceptions import AccessDenied, UserError
from odoo.tests import TransactionCase, tagged


@tagged("-at_install", "post_install")
class TestHouseAssistant(TransactionCase):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.assistant = cls.env.ref("house_standard.user_house_assistant")
        cls.staff = cls.env["res.users"].create(
            {
                "name": "House Staff",
                "login": "house-assistant-test-staff",
                "group_ids": [Command.set([cls.env.ref("base.group_user").id, cls.env.ref("base.group_partner_manager").id])],
            }
        )

    def test_assistant_cannot_authenticate_or_enroll(self) -> None:
        assistant = self.assistant
        users = self.env["res.users"]
        self.assertFalse(assistant.active)
        self.assertFalse(assistant.group_ids)
        self.assertFalse(assistant.email)
        self.assertFalse(assistant.api_key_ids)
        self.assertFalse(assistant.oauth_provider_id)
        self.assertFalse(assistant.oauth_uid)
        self.assertFalse(assistant.partner_id.signup_type)
        if "auth.passkey.key" in self.env:
            self.assertFalse(assistant.auth_passkey_key_ids)

        credentials = (
            {"type": "password", "login": assistant.login, "password": "fixture-password"},
            {"type": "oauth_token", "login": assistant.login, "token": "fixture-oauth-token"},
        )
        for credential in credentials:
            with self.subTest(auth_type=credential["type"]), self.assertRaises(AccessDenied):
                users.authenticate(credential, {"interactive": True})
        with self.assertRaises(AccessDenied):
            users._check_uid_passwd(assistant.id, "fixture-password")
        with self.assertRaises(UserError):
            assistant.get_reset_password_link()

    def test_staff_can_reply_to_assistant_in_discuss_and_chatter(self) -> None:
        partner = self.assistant.partner_id
        self.assertEqual(partner, self.env.ref("house_standard.partner_house_assistant"))
        self.assertTrue(partner.image_128)

        channels = self.env["discuss.channel"].with_user(self.assistant).sudo()
        channels._get_or_create_chat(self.staff.partner_id.ids)
        chat = channels.search([("channel_type", "=", "chat"), ("channel_member_ids.partner_id", "=", partner.id)])
        self.assertEqual(chat.channel_member_ids.partner_id, partner | self.staff.partner_id)
        contact = self.env["res.partner"].with_user(self.staff).create({"name": "House Assistant fixture contact"})
        for thread, subtype in ((chat, "mail.mt_comment"), (contact, "mail.mt_note")):
            with self.subTest(model=thread._name):
                message = thread.sudo().message_post(
                    author_id=partner.id,
                    body="Please check this.",
                    message_type="comment",
                    subtype_xmlid=subtype,
                )
                self.assertEqual(message.with_user(self.staff).author_id, partner)
                reply = thread.with_user(self.staff).message_post(
                    body="Checked.",
                    parent_id=message.id,
                    message_type="comment",
                    subtype_xmlid="mail.mt_comment",
                )
                self.assertEqual(reply.author_id, self.staff.partner_id)
                self.assertEqual(reply.parent_id, message)
