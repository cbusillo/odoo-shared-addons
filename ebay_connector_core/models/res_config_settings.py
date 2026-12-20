import secrets
import time
from typing import Any

from odoo import api, fields, models
from odoo.addons.ebay_connector_core.services.buyer_connection import BUYER_CONSENT_SESSION, buyer_client, buyer_consent
from odoo.exceptions import AccessError, UserError
from odoo.http import request


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    ebay_buyer_connected = fields.Boolean(compute="_compute_ebay_buyer_connection", groups="base.group_system")
    ebay_buyer_configured = fields.Boolean(compute="_compute_ebay_buyer_connection", groups="base.group_system")

    @api.depends_context("uid")
    def _compute_ebay_buyer_connection(self) -> None:
        configured = self.env.user.has_group("base.group_system") and buyer_consent(self.env) is not None
        connected = configured and buyer_client(self.env) is not None
        for settings in self:
            settings.ebay_buyer_configured = configured
            settings.ebay_buyer_connected = connected

    def action_connect_ebay_buyer(self) -> dict[str, Any]:
        self.ensure_one()
        if not self.env.user.has_group("base.group_system"):
            raise AccessError(self.env._("Only Settings administrators can connect an eBay buyer account."))
        consent = buyer_consent(self.env)
        if consent is None:
            raise UserError(self.env._("The eBay buyer application must be configured on a production database."))
        state = secrets.token_urlsafe(32)
        request.session[BUYER_CONSENT_SESSION] = {
            "state": state,
            "started_at": time.time(),
            "uid": self.env.uid,
            "database": self.env.cr.dbname,
            "client_id": consent.application.client_id,
            "runame": consent.runame,
        }
        return {"type": "ir.actions.act_url", "url": consent.consent_url(state), "target": "self"}
