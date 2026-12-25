from datetime import datetime
from unittest.mock import patch

from odoo import fields
from odoo.addons.repair_labor_timer.models.repair_labor_session import MAX_SESSION_HOURS
from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged("post_install", "-at_install")
class TestRepairLabor(TransactionCase):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.mechanic = new_test_user(cls.env, login="repair_mechanic", groups="stock.group_stock_user", tz="America/New_York")
        cls.second_mechanic = new_test_user(cls.env, login="repair_mechanic_two", groups="stock.group_stock_user")
        cls.approver = new_test_user(
            cls.env, login="repair_approver", groups="stock.group_stock_user,hr_timesheet.group_hr_timesheet_approver"
        )
        cls.env["hr.employee"].create(
            [
                {"name": "Mechanic One", "user_id": cls.mechanic.id, "hourly_cost": 40},
                {"name": "Mechanic Two", "user_id": cls.second_mechanic.id, "hourly_cost": 60},
            ]
        )
        cls.repair = cls.env["repair.order"].create({"state": "confirmed"})
        cls.repair_as_mechanic = cls.repair.with_user(cls.mechanic)

    def setUp(self) -> None:
        super().setUp()
        self.enterContext(patch.object(fields.Datetime, "now", return_value=datetime(2026, 11, 3, 14)))

    def test_two_mechanics_post_own_hours_and_cost(self) -> None:
        self.repair_as_mechanic.action_start_repair_labor()
        self.repair_as_mechanic.action_start_repair_labor()
        self.repair.with_user(self.second_mechanic).action_start_repair_labor()
        self.assertEqual(len(self.repair.repair_labor_session_ids), 2)
        self.assertTrue(self.repair_as_mechanic.repair_labor_running)
        self.repair.repair_labor_session_ids.started_at = fields.Datetime.subtract(fields.Datetime.now(), hours=1)
        self.repair_as_mechanic.action_stop_repair_labor()
        self.repair_as_mechanic.action_stop_repair_labor()
        self.assertFalse(self.repair_as_mechanic.repair_labor_running)
        self.assertTrue(self.repair.with_user(self.second_mechanic).repair_labor_running)
        self.repair.with_user(self.second_mechanic).action_stop_repair_labor()
        self.assertEqual(len(self.repair.timesheet_ids), 2)
        self.assertFalse(self.repair.company_id.repair_labor_project_id.message_partner_ids)
        self.assertEqual(self.repair.timesheet_ids.employee_id.user_id, self.mechanic | self.second_mechanic)
        self.assertAlmostEqual(self.repair_as_mechanic.timesheet_total_hours, 2, places=2)
        self.assertAlmostEqual(self.repair.repair_labor_cost, 100, places=1)
        with self.assertRaises(AccessError):
            self.repair_as_mechanic.read(["repair_labor_cost"])

    def test_held_time_can_only_be_corrected_by_an_approver(self) -> None:
        self.repair_as_mechanic.action_start_repair_labor()
        session = self.repair.repair_labor_session_ids
        session.started_at = fields.Datetime.subtract(fields.Datetime.now(), hours=MAX_SESSION_HOURS + 1)
        self.repair_as_mechanic.action_stop_repair_labor()
        self.assertEqual(session.state, "held")
        self.assertFalse(self.repair.timesheet_ids)
        with self.assertRaises(AccessError):
            session.with_user(self.mechanic).action_correct()
        correction = (
            self.env["repair.labor.correction"]
            .with_user(self.approver)
            .create(
                {
                    "session_id": session.id,
                    "hours": MAX_SESSION_HOURS + 0.5,
                }
            )
        )
        correction.action_record()
        self.assertEqual(self.repair.timesheet_total_hours, correction.hours)
        self.assertEqual(self.repair.repair_labor_cost, 40 * correction.hours)
        correction.hours = 0.75
        correction.action_record()
        self.assertEqual(len(self.repair.timesheet_ids), 1)
        self.assertEqual(self.repair.timesheet_total_hours, 0.75)

    def test_short_overnight_timer_is_held_and_approver_can_discard(self) -> None:
        with patch.object(fields.Datetime, "now", return_value=datetime(2026, 11, 3, 5, 30)):
            self.repair_as_mechanic.action_start_repair_labor()
            session = self.repair.repair_labor_session_ids
            session.started_at = fields.Datetime.subtract(fields.Datetime.now(), hours=1)
            self.repair_as_mechanic.action_stop_repair_labor()
        self.assertEqual(session.state, "held")
        self.assertFalse(self.repair.timesheet_ids)
        correction = self.env["repair.labor.correction"].with_user(self.approver).create({"session_id": session.id})
        correction.action_discard()
        self.assertEqual(session.state, "discarded")
        self.assertFalse(self.repair.timesheet_ids)

    def test_missing_rate_leaves_total_unknown(self) -> None:
        self.second_mechanic.employee_id.hourly_cost = 0
        self.repair.with_user(self.second_mechanic).action_start_repair_labor()
        self.repair.repair_labor_session_ids.started_at = fields.Datetime.subtract(fields.Datetime.now(), hours=1)
        self.repair.with_user(self.second_mechanic).action_stop_repair_labor()
        self.assertEqual(self.repair.timesheet_total_hours, 1)
        self.assertFalse(self.repair.repair_labor_cost_known)
        self.second_mechanic.employee_id.hourly_cost = 50
        correction = (
            self.env["repair.labor.correction"]
            .with_user(self.approver)
            .create(
                {
                    "session_id": self.repair.repair_labor_session_ids.id,
                    "hours": 0.5,
                }
            )
        )
        correction.action_record()
        self.assertTrue(self.repair.repair_labor_cost_known)
        self.assertEqual(self.repair.repair_labor_cost, 25)

    def test_empty_finished_repair_has_no_actuals(self) -> None:
        old_repair = self.env["repair.order"].create({"state": "done"})
        self.assertFalse(old_repair.timesheet_total_hours)
        self.assertFalse(old_repair.repair_labor_cost_known)
        with self.assertRaises(UserError):
            old_repair.with_user(self.mechanic).action_start_repair_labor()
