from odoo import models


class IrActionsActions(models.Model):
    _inherit = "ir.actions.actions"

    def get_bindings(self, model_name: str) -> dict:
        bindings = super().get_bindings(model_name)
        reports = bindings.get("report", [])
        if not reports or not self.env.user.has_group("base.group_user"):
            return bindings
        direct_report_ids = set(
            self.env["ir.actions.report"]
            .sudo()
            .browse([report["id"] for report in reports])
            .filtered(lambda report: report.printnode_direct and report.report_type == "qweb-pdf")
            .ids
        )
        for report in reports:
            if report["id"] in direct_report_ids:
                report["printnode_direct"] = True
        return bindings
