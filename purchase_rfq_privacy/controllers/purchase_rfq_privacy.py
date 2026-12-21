from typing import override

from odoo.addons.purchase.controllers.portal import CustomerPortal
from odoo.http import Response


class PurchaseRfqPortal(CustomerPortal):
    @override
    def _show_report(
        self,
        model: "odoo.model.purchase_order",  # noqa: F821
        report_type: str,
        report_ref: str,
        download: bool = False,
    ) -> Response:
        if report_ref == "purchase.action_report_purchase_order" and model.state != "purchase":
            report_ref = "purchase.report_purchase_quotation"
        return super()._show_report(model, report_type, report_ref, download=download)
