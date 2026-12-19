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
        session_info["show_environment_banner"] = self._platform_instance() != "prod"
        return session_info
