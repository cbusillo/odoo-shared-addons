import os

from odoo import api, models


class IrHttp(models.AbstractModel):
    _inherit = "ir.http"

    @api.model
    def _platform_instance(self) -> str:
        return os.environ.get("PLATFORM_INSTANCE", "").strip()

    @api.model
    def session_info(self) -> dict:
        session_info = super().session_info()
        lane = self._platform_instance()
        if lane != "prod":
            session_info["environment_banner"] = {
                "testing": lane == "testing",
                "label": lane.upper() or self.env._("NON-PRODUCTION"),
            }
        return session_info
