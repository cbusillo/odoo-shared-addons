from odoo import models


class IrHttp(models.AbstractModel):
    _inherit = "ir.http"

    def session_info(self) -> dict:
        info = super().session_info()
        if self.env.user._is_internal():
            info["direct_scanner_manual_connection"] = self._platform_instance() != "prod"
            info["direct_scanner_enabled"] = self.env["ir.config_parameter"].sudo().get_bool("direct_scanner.enabled")
        return info
