import hmac
import time
from urllib.error import URLError

from odoo import http
from odoo.addons.ebay_connector_core.services.buyer_connection import (
    BUYER_CALLBACK_PATH,
    BUYER_CONSENT_MAX_AGE,
    BUYER_CONSENT_SESSION,
    buyer_consent,
    save_buyer_grant,
)
from odoo.addons.ebay_connector_core.services.ebay_client import EbayApiError, EbayConnectionError
from odoo.http import Response, request
from werkzeug.exceptions import Forbidden


class EbayBuyerOAuth(http.Controller):
    @http.route(BUYER_CALLBACK_PATH, type="http", auth="public", methods=["GET"])
    def buyer_callback(self, state: str = "", code: str = "", error: str = "", **_kwargs: str) -> Response:
        env = request.env
        if not env.user.has_group("base.group_system"):
            return _result(env._("Return to the Odoo Settings session that started the eBay authorization."), 403)
        consent = buyer_consent(env)
        pending = request.session.get(BUYER_CONSENT_SESSION)
        if (
            consent is None
            or not pending
            or not state.isascii()
            or not hmac.compare_digest(state, pending["state"])
            or not 0 <= time.time() - pending["started_at"] <= BUYER_CONSENT_MAX_AGE
            or pending["uid"] != env.uid
            or pending["database"] != env.cr.dbname
            or pending["client_id"] != consent.application.client_id
            or pending["runame"] != consent.runame
        ):
            return _result(env._("This eBay authorization expired or belongs to a different session. Start again in Settings."), 400)

        request.session.pop(BUYER_CONSENT_SESSION)
        if error or not code:
            return _result(env._("eBay buyer authorization was declined or incomplete. Start again in Settings."), 400)
        try:
            refresh_token = consent.exchange(code)
        except (EbayApiError, EbayConnectionError, OSError, HTTPException):
            return _result(env._("eBay could not authorize the buyer account. Check the buyer scopes and retry from Settings."), 502)
        save_buyer_grant(env, consent, refresh_token)
        response = request.redirect("/odoo/settings")
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response


def _result(message: str, status: int) -> Response:
    return request.make_response(
        message,
        headers=[("Cache-Control", "no-store"), ("Referrer-Policy", "no-referrer"), ("Content-Type", "text/plain; charset=utf-8")],
        status=status,
    )
