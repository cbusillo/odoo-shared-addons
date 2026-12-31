import os

from odoo import models


class IrHttp(models.AbstractModel):
    _inherit = "ir.http"

    def session_info(self) -> dict:
        info = super().session_info()
        if self.env.user._is_internal():
            info["direct_scanner_enabled"] = self.env["ir.config_parameter"].sudo().get_bool("direct_scanner.enabled")
            if info.get("uid") and os.environ.get("PLATFORM_INSTANCE") == "preview":
                info["direct_scanner_practice_labels"] = self.env["direct.scanner"]._practice_labels()
        return info
