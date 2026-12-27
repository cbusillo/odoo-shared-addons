from math import isfinite
from typing import TYPE_CHECKING

from odoo import fields, models
from odoo.exceptions import UserError

if TYPE_CHECKING:
    import odoo


class RepairLaborCorrection(models.TransientModel):
    _name = "repair.labor.correction"
    _description = "Correct Repair Labor"

    session_id = fields.Many2one("repair.labor.session", required=True)
    started_at = fields.Datetime(related="session_id.started_at", compute_sudo=False)
    stopped_at = fields.Datetime(related="session_id.stopped_at", compute_sudo=False)
    session_state = fields.Selection(related="session_id.state", compute_sudo=False)
    hours = fields.Float(string="Actual Labor")

    def _session_to_correct(self) -> "odoo.model.repair_labor_session":
        self.ensure_one()
        self.check_access("write")
        self.session_id._check_correction_access()
        session = self.session_id.with_context({}).sudo()
        session._close_for_correction()
        return session

    def action_record(self) -> dict:
        session = self._session_to_correct()
        if not isfinite(self.hours) or self.hours < 0 or not (self.hours or session.timesheet_id):
            raise UserError(self.env._("Enter a positive duration."))
        session._record_timesheet(self.hours)
        return {"type": "ir.actions.act_window_close"}

    def action_discard(self) -> dict:
        self._session_to_correct()._discard()
        return {"type": "ir.actions.act_window_close"}
