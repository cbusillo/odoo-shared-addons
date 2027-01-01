from datetime import timedelta
from typing import TYPE_CHECKING

from odoo import fields, models
from odoo.addons.house_standard.runtime_identity import house_assistant_origin
from odoo.tools import SQL

RING_NOTIFICATION = "house_standard/assistant_waiting"
UNAVAILABLE_SUBTYPE = "house_standard.mt_assistant_unavailable"
DELAYED_SUBTYPE = "house_standard.mt_assistant_delayed"
TYPING_LIMIT = timedelta(minutes=5)

if TYPE_CHECKING:
    import odoo


class DiscussChannel(models.Model):
    _inherit = "discuss.channel"

    def _find_house_assistant_chat(
        self, partner: "odoo.model.res_partner", assistant: "odoo.model.res_partner"
    ) -> "odoo.model.discuss_channel":
        channels = self.sudo()
        if not assistant or partner == assistant:
            return channels.browse()
        chat = channels.search(
            [
                ("channel_type", "=", "chat"),
                ("member_indices", "=", channels._member_indices(partner | assistant, self.env["mail.guest"])),
            ],
            limit=1,
        )
        return chat if chat.channel_member_ids.partner_id == partner | assistant else channels.browse()

    def _message_post_after_hook(self, message: "odoo.model.mail_message") -> None:
        super()._message_post_after_hook(message)
        if message.message_type != "comment" or self.channel_type != "chat" or not house_assistant_origin():
            return
        assistant = self.env.ref("house_standard.partner_house_assistant", raise_if_not_found=False)
        partners = self.sudo().channel_member_ids.partner_id
        if not assistant or assistant not in partners or len(partners - assistant) != 1:
            return
        if message.author_id == assistant:
            self._serialize_house_assistant_reply()
            self._notify_house_assistant_typing(False)
        elif (
            self.env.user.active
            and self.env.user._is_internal()
            and message.author_id == self.env.user.partner_id
            and message.author_id in partners
        ):
            self.env.user._bus_send(RING_NOTIFICATION, {})

    def _serialize_house_assistant_reply(self) -> None:
        self.ensure_one()
        self.env.cr.execute(SQL("UPDATE discuss_channel SET write_date = write_date WHERE id = %s", self.id))

    def _notify_house_assistant_typing(self, is_typing: bool) -> None:
        self.ensure_one()
        assistant = self.env.ref("house_standard.partner_house_assistant")
        members = self.sudo().channel_member_ids
        members.filtered(lambda member: member.partner_id == assistant)._notify_typing(is_typing)

    def _find_house_assistant_question(
        self, assistant: "odoo.model.res_partner", *, unless_noticed: str | None = None
    ) -> "odoo.model.mail_message":
        self.ensure_one()
        partner = self.channel_member_ids.partner_id - assistant
        messages = self.env["mail.message"].sudo()
        domain = [("model", "=", self._name), ("res_id", "=", self.id)]
        latest_comment = messages.search(
            [*domain, ("message_type", "=", "comment"), ("author_id", "in", (partner | assistant).ids)],
            order="id desc",
            limit=1,
        )
        if latest_comment.author_id != partner:
            return messages.browse()
        if not unless_noticed:
            return latest_comment
        latest_assistant_response = messages.search(
            [
                *domain,
                ("author_id", "=", assistant.id),
                "|",
                ("message_type", "=", "comment"),
                "&",
                ("message_type", "=", "notification"),
                ("subtype_id", "=", self.env.ref(unless_noticed).id),
            ],
            order="id desc",
            limit=1,
        )
        return messages.browse() if latest_assistant_response.message_type == "notification" else latest_comment

    def _show_house_assistant_typing(self, assistant: "odoo.model.res_users") -> bool:
        question = self._find_house_assistant_question(assistant.partner_id)
        if not question:
            return False
        self._serialize_house_assistant_reply()
        still_soon = fields.Datetime.now() - question.create_date < TYPING_LIMIT
        self._notify_house_assistant_typing(still_soon)
        if not still_soon:
            self._post_house_assistant_notice(
                assistant, DELAYED_SUBTYPE, self.env._("This is taking longer. Your question is not lost.")
            )
        return still_soon

    def _post_house_assistant_unavailable(self, assistant: "odoo.model.res_users") -> None:
        self._notify_house_assistant_typing(False)
        self._post_house_assistant_notice(
            assistant, UNAVAILABLE_SUBTYPE, self.env._("Nobody is listening right now. Please try again later.")
        )

    def _post_house_assistant_notice(self, assistant: "odoo.model.res_users", subtype: str, body: str) -> None:
        if not self._find_house_assistant_question(assistant.partner_id, unless_noticed=subtype):
            return
        self._serialize_house_assistant_reply()
        self.with_user(assistant).sudo().message_post(body=body, message_type="notification", subtype_xmlid=subtype)
