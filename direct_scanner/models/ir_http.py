from odoo import models


class IrHttp(models.AbstractModel):
    _inherit = "ir.http"

    def session_info(self) -> dict:
        info = super().session_info()
        if self.env.user._is_internal():
            parameters = self.env["ir.config_parameter"].sudo()
            info["direct_scanner_enabled"] = parameters.get_bool("direct_scanner.enabled")
            info["direct_scanner_keeps_scans"] = parameters.get_bool("direct_scanner.keeps_scans")
        return info
