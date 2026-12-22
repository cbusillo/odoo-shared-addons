from odoo import api, models


class IrActionsActions(models.Model):
    _inherit = "ir.actions.actions"

    @api.model
    def get_bindings(self, model_name: str) -> dict:
        bindings = super().get_bindings(model_name)
        reports = bindings.get("report", [])
        if not reports or not self.env.user.has_group("base.group_user"):
            return bindings
        direct_reports = (
            self.env["ir.actions.report"]
            .sudo()
            .search(
                [
                    ("id", "in", [report["id"] for report in reports]),
                    ("printnode_direct", "=", True),
                    ("report_type", "=", "qweb-pdf"),
                ]
            )
        )
        direct_report_ids = set(direct_reports.ids)
        for report in reports:
            if report["id"] in direct_report_ids:
                report["printnode_direct"] = True
        return bindings
