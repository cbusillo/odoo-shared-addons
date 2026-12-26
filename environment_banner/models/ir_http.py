import os
import re
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from odoo import api, models

if TYPE_CHECKING:
    import odoo

PWA_ICON_PATH = "/environment_banner/pwa-icon"
HTTPS_ORIGIN = re.compile(r"https://(?:[a-zA-Z0-9.-]+|\[[0-9a-fA-F:.]+\])(?::[0-9]+)?")


class IrHttp(models.AbstractModel):
    _inherit = "ir.http"

    @api.model
    def _platform_instance(self) -> str:
        return os.environ.get("PLATFORM_INSTANCE", "").strip()

    @api.model
    def _is_release_review_testing(self) -> bool:
        return os.environ.get("PLATFORM_INSTANCE") == "testing"

    @api.model
    def _release_review_origin(self) -> str | None:
        if not self._is_release_review_testing():
            return None
        origin = os.environ.get("LAUNCHPLANE_ORIGIN", "")
        if not HTTPS_ORIGIN.fullmatch(origin):
            return None
        try:
            port = urlsplit(origin).port
        except ValueError:
            return None
        return origin if port != 0 else None

    @api.model
    def session_info(self) -> dict:
        session_info = super().session_info()
        lane = self._platform_instance()
        if lane != "prod":
            session_info["environment_banner"] = {
                "testing": lane == "testing",
                "label": lane.upper() or self.env._("NON-PRODUCTION"),
            }
        if origin := self._release_review_origin():
            session_info["environment_banner"]["review_origin"] = origin
        return session_info

    @api.model
    def _pwa_company(self) -> "odoo.model.res_company":
        return self.env["res.company"]._get_main_company()

    @api.model
    def _pwa_name(self, default: str) -> str:
        name = self._pwa_company().name or default
        lane = self._platform_instance()
        if lane == "prod":
            return name
        lane_name = lane.replace("-", " ").replace("_", " ").title() or self.env._("Non-production")
        return f"{name} {lane_name}"

    @api.model
    def _pwa_has_company_icon(self) -> bool:
        return self._platform_instance() == "prod" and not self._pwa_company().uses_default_logo

    @api.model
    def _pwa_apple_touch_icon(self) -> str:
        if self._pwa_has_company_icon():
            return f"{PWA_ICON_PATH}/180"
        return "/web/static/img/odoo-icon-ios.png"
