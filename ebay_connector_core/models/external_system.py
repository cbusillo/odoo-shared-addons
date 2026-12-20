from odoo import api, models
from odoo.addons.ebay_connector_core.services.ebay_ids import EBAY_SYSTEM_CODE


class ExternalSystem(models.Model):
    _inherit = "external.system"

    @api.model
    def _ensure_ebay_connector_system(self) -> None:
        self.ensure_system(code=EBAY_SYSTEM_CODE, name="eBay", url="https://www.ebay.com")
