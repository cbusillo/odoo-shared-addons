from typing import override

from odoo import models


class PurchaseOrder(models.Model):
    _inherit = "purchase.order"

    @override
    def _get_edi_builders(self) -> list["odoo.model.base"]:  # noqa: F821
        self.ensure_one()
        if self.state != "purchase":
            return []
        return super()._get_edi_builders()
