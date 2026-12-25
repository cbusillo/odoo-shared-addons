from odoo import fields, models


class ResCompany(models.Model):
    _inherit = "res.company"

    repair_labor_project_id = fields.Many2one("project.project", copy=False, check_company=True, groups="base.group_system")

    def _repair_labor_project(self) -> "odoo.model.project_project":
        self.ensure_one()
        company = self.sudo()
        if not company.repair_labor_project_id:
            company.repair_labor_project_id = (
                self.env["project.project"]
                .sudo()
                .with_company(company)
                .with_context(mail_create_nosubscribe=True)
                .create(
                    {
                        "name": self.env._("Repair Labor"),
                        "company_id": company.id,
                        "allow_timesheets": True,
                        "privacy_visibility": "followers",
                        "user_id": False,
                    }
                )
            )
        return company.repair_labor_project_id
