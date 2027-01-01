from odoo.addons.house_standard.runtime_identity import WELCOME_SESSION_KEY, house_assistant_origin
from odoo.http import Controller, request, route


class HouseAssistant(Controller):
    @route("/house_standard/assistant/waiting", type="jsonrpc", auth="user", methods=["POST"])
    def waiting(self) -> bool:
        user = request.env.user
        if not house_assistant_origin() or not user.active or not user._is_internal():
            return False
        # noinspection PyUnresolvedReferences
        if request.session.pop(WELCOME_SESSION_KEY, None) == user.id:
            user._open_house_assistant_chats()
        assistant = request.env.ref("house_standard.partner_house_assistant")
        chat = request.env["discuss.channel"]._find_house_assistant_chat(user.partner_id, assistant)
        return bool(chat and chat._find_house_assistant_question(assistant))

    @route("/house_standard/assistant/typing", type="jsonrpc", auth="user", methods=["POST"])
    def typing(self) -> bool:
        user = request.env.user
        if not house_assistant_origin() or not user.active or not user._is_internal():
            return False
        assistant = request.env.ref("house_standard.user_house_assistant").sudo()
        chat = request.env["discuss.channel"]._find_house_assistant_chat(user.partner_id, assistant.partner_id)
        return bool(chat) and chat._show_house_assistant_typing(assistant)

    @route("/house_standard/assistant/unavailable", type="jsonrpc", auth="user", methods=["POST"])
    def unavailable(self) -> bool:
        user = request.env.user
        if not house_assistant_origin() or not user.active or not user._is_internal():
            return False
        assistant = request.env.ref("house_standard.user_house_assistant").sudo()
        chat = request.env["discuss.channel"]._find_house_assistant_chat(user.partner_id, assistant.partner_id)
        if chat:
            chat._post_house_assistant_unavailable(assistant)
        return False
