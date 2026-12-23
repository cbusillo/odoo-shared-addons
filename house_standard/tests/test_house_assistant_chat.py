import json
import os
from unittest.mock import patch

from odoo import SUPERUSER_ID, Command, api
from odoo.addons.house_standard.runtime_identity import PLATFORM_ENV, RUNTIME_ENV
from odoo.tests import TransactionCase, tagged

TESTING = ({"environment_kind": "stable", "instance": "testing"}, "testing")
PREVIEW = ({"environment_kind": "preview", "instance": "pr-342"}, "preview")
PRODUCTION = ({"environment_kind": "stable", "instance": "prod"}, "prod")


@tagged("-at_install", "post_install")
class TestHouseAssistantOpensChat(TransactionCase):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.assistant = cls.env.ref("house_standard.user_house_assistant")
        cls.provider = cls.env.ref("auth_oauth.provider_openerp")
        cls.staff_template = cls.env["res.users"].create(
            [
                {
                    "name": "Staff sign-in template",
                    "login": "house-assistant-chat-template",
                    "active": False,
                    "group_ids": [Command.set(cls.env.ref("base.group_user").ids)],
                }
            ]
        )

    @staticmethod
    def _on_lane(lane: tuple[object, str]) -> patch.dict:
        identity, platform_instance = lane
        runtime = identity if isinstance(identity, str) else json.dumps(identity)
        return patch.dict(os.environ, {RUNTIME_ENV: runtime, PLATFORM_ENV: platform_instance})

    def _sign_in_first_time(self, login: str, **values: object) -> "odoo.model.res_users":
        self.env.flush_all()
        anonymous_env = api.Environment(self.env.cr, None, {})
        template = self.staff_template.with_env(anonymous_env).with_user(SUPERUSER_ID).with_context(no_reset_password=True)
        with patch.object(self.env.cr.transaction, "default_env", anonymous_env), self.env.cr.savepoint():
            user = template.copy(
                {
                    "name": login,
                    "login": login,
                    "oauth_provider_id": self.provider.id,
                    "oauth_uid": f"subject-{login}",
                    "active": True,
                    **values,
                }
            )
            template.env.flush_all()
            return user

    def _assistant_chat(self, user: "odoo.model.res_users") -> "odoo.model.discuss_channel":
        return self.env["discuss.channel"].search(
            [
                ("channel_type", "=", "chat"),
                ("channel_member_ids.partner_id", "=", self.assistant.partner_id.id),
                ("channel_member_ids.partner_id", "=", user.partner_id.id),
            ]
        )

    def test_first_sign_in_on_testing_or_preview_opens_one_assistant_chat_without_email(self) -> None:
        for name, lane in (("testing", TESTING), ("preview", PREVIEW)):
            with self.subTest(lane=name), self._on_lane(lane):
                mail_before = self.env["mail.mail"].sudo().search_count([])
                login = f"house-chat-{name}@example.test"
                with self.assertNoLogs("odoo.addons.house_standard", level="ERROR"):
                    user = self._sign_in_first_time(login, email=login, notification_type="email")

                chat = self._assistant_chat(user)
                self.assertEqual(len(chat), 1)
                self.assertEqual(chat.channel_member_ids.partner_id, self.assistant.partner_id | user.partner_id)
                self.assertEqual(len(chat.message_ids), 1)
                self.assertEqual(chat.message_ids.author_id, self.assistant.partner_id)
                self.assertEqual(chat.message_ids.message_type, "comment")
                self.assertFalse(chat.message_ids.notification_ids.filtered(lambda note: note.notification_type == "email"))
                self.assertEqual(self.env["mail.mail"].sudo().search_count([]), mail_before)

    def test_assistant_stays_archived_without_access_after_opening_chats(self) -> None:
        with self._on_lane(TESTING):
            self._sign_in_first_time("house-chat-archived@example.test")
        self.assertFalse(self.assistant.active)
        self.assertFalse(self.assistant.partner_id.active)
        self.assertFalse(self.assistant.group_ids)

    def test_production_or_unrecognized_identity_opens_no_chat(self) -> None:
        lanes = {
            "production": PRODUCTION,
            "production name": ({"environment_kind": "stable", "instance": "Production"}, "prod"),
            "preview named prod": ({"environment_kind": "preview", "instance": "prod"}, "preview"),
            "preview named testing": ({"environment_kind": "preview", "instance": "testing"}, "preview"),
            "other stable lane": ({"environment_kind": "stable", "instance": "staging"}, "staging"),
            "testing identity on a production process": (TESTING[0], "prod"),
            "preview identity on a production process": (PREVIEW[0], "prod"),
            "testing identity without a platform instance": (TESTING[0], ""),
            "malformed": ("{not json", "testing"),
            "empty": ("", "testing"),
        }
        for index, (name, lane) in enumerate(lanes.items()):
            with self.subTest(lane=name), self._on_lane(lane):
                user = self._sign_in_first_time(f"house-chat-none-{index}@example.test")
                self.assertFalse(self._assistant_chat(user))

    def test_portal_and_admin_created_users_get_nothing(self) -> None:
        with self._on_lane(TESTING):
            portal = self.env["res.users"].create(
                {
                    "name": "Portal signer",
                    "login": "house-chat-portal@example.test",
                    "oauth_provider_id": self.provider.id,
                    "oauth_uid": "subject-portal",
                    "group_ids": [Command.set(self.env.ref("base.group_portal").ids)],
                }
            )
            admin_created = self.env["res.users"].create({"name": "Made by admin", "login": "house-chat-admin-made"})
        self.assertFalse(self._assistant_chat(portal))
        self.assertFalse(self._assistant_chat(admin_created))

    def test_user_who_already_has_assistant_chat_gets_nothing_new(self) -> None:
        partner = self.env["res.partner"].create({"name": "Already chatting"})
        chats = self.env["discuss.channel"].with_user(self.assistant).sudo()
        chat = chats._get_or_create_chat(partner.ids)
        chat.message_post(author_id=self.assistant.partner_id.id, body="Earlier", message_type="comment")
        with self._on_lane(TESTING):
            user = self._sign_in_first_time("house-chat-existing@example.test", partner_id=partner.id)
        self.assertEqual(self._assistant_chat(user), chat)
        self.assertEqual(len(chat.message_ids), 1)
