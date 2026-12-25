from typing import TYPE_CHECKING

from odoo import api, fields, models
from odoo.exceptions import UserError

if TYPE_CHECKING:
    import odoo


class RepairOrder(models.Model):
    _inherit = "repair.order"

    repair_labor_session_ids = fields.One2many("repair.labor.session", "repair_order_id", string="Labor")
    repair_labor_running = fields.Boolean(compute="_compute_repair_labor_running", compute_sudo=True)
    repair_labor_cost = fields.Monetary(
        string="Labor Cost",
        compute="_compute_repair_labor_cost",
        compute_sudo=True,
        currency_field="repair_labor_currency_id",
        groups="hr.group_hr_user",
    )
    repair_labor_cost_known = fields.Boolean(compute="_compute_repair_labor_cost", compute_sudo=True, groups="hr.group_hr_user")

    repair_labor_currency_id = fields.Many2one(related="company_id.currency_id")

    @api.depends_context("uid")
    @api.depends("repair_labor_session_ids.user_id", "repair_labor_session_ids.stopped_at")
    def _compute_repair_labor_running(self) -> None:
        for repair in self:
            repair.repair_labor_running = any(
                session.user_id.id == self.env.uid and not session.stopped_at for session in repair.repair_labor_session_ids
            )

    @api.depends(
        "repair_labor_currency_id",
        "timesheet_ids.unit_amount",
        "timesheet_ids.amount",
        "timesheet_ids.currency_id",
        "timesheet_ids.account_id.currency_id",
        "timesheet_ids.date",
    )
    def _compute_repair_labor_cost(self) -> None:
        for repair in self:
            lines = repair.timesheet_ids.filtered("unit_amount")
            repair.repair_labor_cost_known = bool(lines) and all(lines.mapped("amount"))
            repair.repair_labor_cost = (
                -sum(
                    (line.account_id.currency_id or line.currency_id)._convert(
                        line.amount, repair.repair_labor_currency_id, repair.company_id, line.date
                    )
                    for line in lines
                )
                if repair.repair_labor_cost_known
                else 0.0
            )

    def action_start_repair_labor(self) -> None:
        self.ensure_one()
        self.check_access("write")
        if self.state != "confirmed":
            raise UserError(self.env._("Confirm the repair before starting work."))
        self._start_repair_labor()

    def action_stop_repair_labor(self) -> None:
        self._stop_repair_labor()

    def _running_repair_labor(self) -> "odoo.model.repair_labor_session":
        return (
            self.env["repair.labor.session"]
            .with_context({})
            .sudo()
            .search([("user_id", "=", self.env.uid), ("stopped_at", "=", False)], limit=1)
        )

    def _start_repair_labor(self) -> "odoo.model.repair_labor_session":
        self.ensure_one()
        self.check_access("write")
        if self.state in ("done", "cancel"):
            raise UserError(self.env._("Work cannot start on a finished or cancelled repair."))
        running = self._running_repair_labor()
        if running.repair_order_id.id == self.id:
            return running.with_env(self.env)
        employee = (
            self.env["hr.employee"]
            .sudo()
            .search(
                [
                    ("user_id", "=", self.env.uid),
                    ("company_id", "=", self.company_id.id),
                ],
                limit=1,
            )
        )
        if not employee:
            raise UserError(self.env._("Link your user to an employee in this company before starting work."))
        started_at = fields.Datetime.now()
        return running._switch_to_repair(self, employee, started_at).with_env(self.env)

    def _stop_repair_labor(self, *, session: "odoo.model.repair_labor_session | None" = None) -> "odoo.model.repair_labor_session":
        self.ensure_one()
        self.check_access("write")
        running = self._running_repair_labor()
        if running.repair_order_id.id != self.id or (session is not None and session != running):
            return self.env["repair.labor.session"]
        running._stop(fields.Datetime.now())
        return running.with_env(self.env)
