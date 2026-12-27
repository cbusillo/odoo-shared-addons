import logging
from typing import TYPE_CHECKING

from odoo import api, fields, models
from odoo.addons.house_standard.runtime_identity import WELCOME_SESSION_KEY, house_assistant_origin, is_testing_lane
from odoo.http import request

if TYPE_CHECKING:
    import odoo

_logger = logging.getLogger(__name__)


class ResUsers(models.Model):
    _inherit = "res.users"

    backend_color_scheme = fields.Selection(
        [("light", "Light"), ("dark", "Dark"), ("device", "Follow the device")],
        string="Appearance",
        compute="_compute_backend_color_scheme",
        inverse="_inverse_backend_color_scheme",
        user_writeable=True,
        required=True,
    )

    @api.depends("dark_mode", "dark_mode_device_dependent")
    def _compute_backend_color_scheme(self) -> None:
        for user in self:
            user.backend_color_scheme = "device" if user.dark_mode_device_dependent else ("dark" if user.dark_mode else "light")

    def _inverse_backend_color_scheme(self) -> None:
        for user in self:
            scheme = user.backend_color_scheme
            user.write({"dark_mode": scheme == "dark", "dark_mode_device_dependent": scheme == "device"})

    @api.model_create_multi
    def create(self, vals_list: list["odoo.values.res_users"]) -> "odoo.model.res_users":
        users = super().create(vals_list)
        if is_testing_lane() and not house_assistant_origin():
            users._signed_in_staff()._open_house_assistant_chats()
        return users

    def _after_session_login(self) -> None:
        super()._after_session_login()
        if (
            house_assistant_origin()
            and request
            and request.dispatcher.routing_type == "http"
            and self.active
            and self._is_internal()
        ):
            # noinspection PyUnresolvedReferences
            request.session[WELCOME_SESSION_KEY] = self.id

    def _signed_in_staff(self) -> "odoo.model.res_users":
        return self.filtered(lambda user: user.active and bool(user.oauth_uid) and user._is_internal())

    def _open_house_assistant_chats(self) -> None:
        assistant = self.env.ref("house_standard.user_house_assistant", raise_if_not_found=False)
        if not self or not assistant:
            return
        self.env.flush_all()
        for user in self:
            # noinspection PyBroadException
            try:
                with self.env.cr.savepoint():
                    user._open_house_assistant_chat(assistant)
            except Exception:
                _logger.exception("House Assistant could not open a chat with user %s", user.id)

    def _open_house_assistant_chat(self, assistant: "odoo.model.res_users") -> None:
        self.ensure_one()
        channels = self.env["discuss.channel"].with_user(assistant).sudo()
        chat: "odoo.model.discuss_channel" = channels._find_house_assistant_chat(self.partner_id, assistant.partner_id)
        if not chat:
            # noinspection PyTypeChecker
            chat = channels._get_or_create_chat(self.partner_id.ids)
        if chat.message_ids:
            return
        chat.message_post(
            author_id=assistant.partner_id.id,
            body=self.env._("Hi, I'm the House Assistant. You can ask questions about this test site here."),
            message_type="comment",
            subtype_xmlid="mail.mt_comment",
        )
