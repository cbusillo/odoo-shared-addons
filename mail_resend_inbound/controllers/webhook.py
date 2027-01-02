import json

from odoo import http
from odoo.addons.mail_resend_inbound import resend_api
from odoo.http import request

MAX_EVENT_BYTES = 1024 * 1024


class ResendInboundWebhook(http.Controller):
    # noinspection PyArgumentList
    @http.route(
        "/mail_resend_inbound/webhook",
        type="http",
        auth="public",
        methods=["POST"],
        csrf=False,
        save_session=False,
        max_content_length=MAX_EVENT_BYTES,
    )
    def receive(self) -> http.Response:
        if not resend_api.is_webhook_open(request.env):
            raise request.not_found()
        body = request.httprequest.get_data()
        if not resend_api.is_signature_valid(request.httprequest.headers, body):
            return request.make_response("", status=401)
        event = json.loads(body)
        if event.get("type") == "email.received":
            request.env["mail.resend.inbound"].sudo()._add_missing([event["data"]["email_id"]])
        return request.make_response("")
