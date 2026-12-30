import logging
from datetime import date, datetime
from typing import TYPE_CHECKING, Self

from odoo import api, fields, models
from odoo.exceptions import AccessError, ConcurrencyError, UserError
from psycopg2 import IntegrityError

if TYPE_CHECKING:
    import odoo

_logger = logging.getLogger(__name__)

MAX_SESSION_HOURS = 8


class RepairLaborSession(models.Model):
    _name = "repair.labor.session"
    _description = "Repair Labor Session"
    _order = "started_at desc, id desc"
    _check_company_auto = True

    repair_order_id = fields.Many2one("repair.order", required=True, ondelete="restrict", index=True)
    company_id = fields.Many2one(related="repair_order_id.company_id", store=True)
    employee_id = fields.Many2one("hr.employee", required=True, ondelete="restrict", check_company=True)
    user_id = fields.Many2one("res.users", required=True, ondelete="restrict")
    started_at = fields.Datetime(required=True)
    stopped_at = fields.Datetime()
    timesheet_id = fields.Many2one("account.analytic.line", ondelete="restrict", index=True, check_company=True)
    discarded = fields.Boolean()
    state = fields.Selection(
        [("running", "Running"), ("held", "Held"), ("recorded", "Recorded"), ("discarded", "Discarded")],
        compute="_compute_state",
    )
    duration_hours = fields.Float(string="Actual Labor", related="timesheet_id.unit_amount")

    _one_running_per_user = models.UniqueIndex(
        "(user_id) WHERE stopped_at IS NULL", "Use Stop Timer to end your current repair timer first."
    )

    @api.depends("stopped_at", "timesheet_id", "discarded")
    def _compute_state(self) -> None:
        for session in self:
            if session.timesheet_id:
                session.state = "recorded"
            elif session.discarded:
                session.state = "discarded"
            elif session.stopped_at:
                session.state = "held"
            else:
                session.state = "running"

    def _switch_to_repair(self, repair: "odoo.model.repair_order", employee: "odoo.model.hr_employee", at: datetime) -> Self:
        try:
            with self.env.cr.savepoint():
                if self:
                    self._stop(at)
                    self.flush_recordset(["stopped_at"])
                return self.create(
                    {"repair_order_id": repair.id, "employee_id": employee.id, "user_id": self.env.uid, "started_at": at}
                )
        except IntegrityError as error:
            if error.diag.constraint_name != self._one_running_per_user.full_name(self):
                raise
            raise ConcurrencyError from error

    def _stop(self, stopped_at: datetime) -> None:
        self.ensure_one()
        hours = (stopped_at - self.started_at).total_seconds() / 3600
        self.stopped_at = stopped_at
        if not hours:
            self.discarded = True
        if not self._can_post_elapsed_time(hours):
            return
        try:
            with self.env.cr.savepoint():
                self._record_timesheet(hours)
        except UserError as error:
            _logger.warning("Repair labor session %s is held because timesheet posting failed: %s", self.id, error)

    def _can_post_elapsed_time(self, hours: float) -> bool:
        return (
            0 < hours <= MAX_SESSION_HOURS
            and self.repair_order_id.state != "cancel"
            and self._work_date(self.started_at) == self._work_date(self.stopped_at)
        )

    def _work_date(self, at: datetime) -> date:
        timezone = self.user_id.tz or self.company_id.partner_id.tz or "UTC"
        return fields.Datetime.context_timestamp(self.with_context(tz=timezone), at).date()

    def _record_timesheet(self, hours: float) -> None:
        self.ensure_one()
        if self.timesheet_id:
            self.timesheet_id.unit_amount = hours
            return
        company = self.company_id
        self.timesheet_id = (
            self.env["account.analytic.line"]
            .with_company(company)
            .create(
                {
                    "name": self.env._("Repair Labor"),
                    "repair_order_id": self.repair_order_id.id,
                    "project_id": company._repair_labor_project().id,
                    "company_id": company.id,
                    "employee_id": self.employee_id.id,
                    "date": self._work_date(self.started_at),
                    "unit_amount": hours,
                }
            )
        )

    def _close_for_correction(self) -> None:
        self.lock_for_update(allow_referencing=True)
        if not self.stopped_at:
            self.stopped_at = fields.Datetime.now()

    def _discard(self) -> None:
        if self.timesheet_id:
            raise UserError(self.env._("This time is already recorded. Correct its hours instead."))
        self.discarded = True

    def _check_correction_access(self) -> None:
        self.ensure_one()
        self.check_access("read")
        self.repair_order_id.check_access("write")
        if not self.env.user.has_group("hr_timesheet.group_hr_timesheet_approver"):
            raise AccessError(self.env._("A timesheet approver must correct repair labor."))
        if self.discarded:
            raise UserError(self.env._("This repair labor session was discarded."))

    def action_correct(self) -> dict:
        self._check_correction_access()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Correct Repair Labor"),
            "res_model": "repair.labor.correction",
            "view_mode": "form",
            "target": "new",
            "context": {"default_session_id": self.id, "default_hours": self.duration_hours},
        }
