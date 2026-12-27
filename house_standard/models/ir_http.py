from odoo import api, models
from odoo.addons.house_standard.runtime_identity import house_assistant_origin


class IrHttp(models.AbstractModel):
    _inherit = "ir.http"

    @api.model
    def session_info(self) -> dict:
        info = super().session_info()
        if self.env.user.active and self.env.user._is_internal() and (origin := house_assistant_origin()):
            info["house_assistant_origin"] = origin
        return info
