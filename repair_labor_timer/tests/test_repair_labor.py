from unittest.mock import patch

from odoo import Command, fields
from odoo.addons.repair_labor_timer.models.repair_labor_session import MAX_SESSION_HOURS
from odoo.exceptions import AccessError, ConcurrencyError, UserError
from odoo.service.model import call_kw
from odoo.tests import TransactionCase, mute_logger, new_test_user, tagged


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
        self.enterContext(patch.object(fields.Datetime, "now", return_value=fields.Datetime.to_datetime("2026-11-03 14:00:00")))

    def test_two_mechanics_post_own_hours_and_cost(self) -> None:
        self.repair_as_mechanic.action_start_repair_labor()
        self.repair_as_mechanic.action_start_repair_labor()
        repair_as_second_mechanic = self.repair.with_user(self.second_mechanic)
        repair_as_second_mechanic.action_start_repair_labor()
        self.assertEqual(len(self.repair.repair_labor_session_ids), 2)
        self.assertTrue(self.repair_as_mechanic.repair_labor_running)
        self.assertEqual(self.repair_as_mechanic.repair_labor_elapsed_seconds, 0)
        first_session = self.repair.repair_labor_session_ids.filtered(lambda session: session.user_id == self.mechanic)
        first_session.started_at = fields.Datetime.subtract(fields.Datetime.now(), hours=1)
        self.assertEqual(self.repair_as_mechanic.repair_labor_elapsed_seconds, 3600)
        self.assertEqual(repair_as_second_mechanic.repair_labor_elapsed_seconds, 0)
        self.repair.repair_labor_session_ids.started_at = fields.Datetime.subtract(fields.Datetime.now(), hours=1)
        self.repair_as_mechanic.action_stop_repair_labor()
        self.repair_as_mechanic.action_stop_repair_labor()
        self.assertFalse(self.repair_as_mechanic.repair_labor_running)
        self.assertEqual(self.repair_as_mechanic.repair_labor_elapsed_seconds, 0)
        self.assertTrue(repair_as_second_mechanic.repair_labor_running)
        repair_as_second_mechanic.action_stop_repair_labor()
        self.assertEqual(len(self.repair.timesheet_ids), 2)
        self.assertFalse(self.repair.company_id.repair_labor_project_id.message_partner_ids)
        self.assertEqual(self.repair.timesheet_ids.employee_id.user_id, self.mechanic | self.second_mechanic)
        self.assertAlmostEqual(self.repair_as_mechanic.timesheet_total_hours, 2, places=2)
        self.assertAlmostEqual(self.repair.repair_labor_cost, 100, places=1)
        with self.assertRaises(AccessError):
            self.repair_as_mechanic.read(["repair_labor_cost"])

    def test_short_recorded_session_keeps_duration_and_cost(self) -> None:
        repair = self.repair.with_user(self.second_mechanic)
        session = repair._start_repair_labor()
        session.sudo().started_at = fields.Datetime.subtract(fields.Datetime.now(), seconds=30)
        repair.action_stop_repair_labor()
        self.assertEqual(session.state, "recorded")
        self.assertAlmostEqual(session.duration_hours, 30 / 3600)
        self.assertAlmostEqual(self.repair.repair_labor_cost, 0.5)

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

    def test_posted_time_is_corrected_to_zero_instead_of_discarded(self) -> None:
        self.repair_as_mechanic.action_start_repair_labor()
        session = self.repair.repair_labor_session_ids
        session.started_at = fields.Datetime.subtract(fields.Datetime.now(), hours=1)
        self.repair_as_mechanic.action_stop_repair_labor()
        timesheet = session.timesheet_id
        correction = self.env["repair.labor.correction"].with_user(self.approver).create({"session_id": session.id})
        with self.assertRaises(UserError):
            correction.action_discard()
        self.assertEqual(session.timesheet_id, timesheet)
        self.assertEqual(self.repair.timesheet_total_hours, 1)
        correction.hours = 0
        correction.action_record()
        self.assertEqual(session.timesheet_id, timesheet)
        self.assertEqual(session.state, "recorded")
        self.assertFalse(self.repair.timesheet_total_hours)

    def test_short_overnight_timer_is_held_and_approver_can_discard(self) -> None:
        with patch.object(fields.Datetime, "now", return_value=fields.Datetime.to_datetime("2026-11-03 05:30:00")):
            self.repair_as_mechanic.action_start_repair_labor()
            session = self.repair.repair_labor_session_ids
            session.started_at = fields.Datetime.subtract(fields.Datetime.now(), hours=1)
            self.repair_as_mechanic.action_stop_repair_labor()
        self.assertEqual(session.state, "held")
        self.assertFalse(self.repair.timesheet_ids)
        correction = self.env["repair.labor.correction"].with_user(self.approver).create({"session_id": session.id})
        with self.assertRaises(UserError):
            correction.action_record()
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

    def test_button_switch_posts_elapsed_time_at_the_new_start(self) -> None:
        old_session = self.repair_as_mechanic._start_repair_labor()
        old_session.sudo().started_at = fields.Datetime.subtract(fields.Datetime.now(), hours=1)
        next_repair = self.env["repair.order"].create({"state": "confirmed"}).with_user(self.mechanic)

        self.assertIsNone(call_kw(next_repair, "action_start_repair_labor", [next_repair.ids], {}))

        new_session = next_repair._start_repair_labor()
        self.assertEqual(new_session, next_repair.repair_labor_session_ids)
        self.assertEqual(old_session.stopped_at, new_session.started_at)
        self.assertEqual(old_session.duration_hours, 1)
        self.assertFalse(self.repair_as_mechanic.repair_labor_running)
        self.assertTrue(next_repair.repair_labor_running)
        self.assertFalse(self.repair_as_mechanic._stop_repair_labor())
        self.assertEqual(new_session.state, "running")

    def test_switch_from_repair_outside_active_company(self) -> None:
        other_company = self.env["res.company"].create({"name": "Other Repair Company"})
        self.mechanic.company_ids = [Command.link(other_company.id)]
        self.env["hr.employee"].create(
            {"name": "Other Company Mechanic", "user_id": self.mechanic.id, "company_id": other_company.id}
        )
        other_repair = self.env["repair.order"].with_company(other_company).create({"state": "confirmed"})
        old_session = other_repair.with_user(self.mechanic).with_context(allowed_company_ids=other_company.ids)._start_repair_labor()
        old_session.sudo().started_at = fields.Datetime.subtract(fields.Datetime.now(), hours=1)
        current_repair = self.repair_as_mechanic.with_context(allowed_company_ids=self.repair.company_id.ids)
        with self.assertRaises(AccessError):
            other_repair.with_env(current_repair.env).check_access("write")
        with self.assertRaises(AccessError):
            other_repair.with_env(current_repair.env)._start_repair_labor()

        current_repair.action_start_repair_labor()

        self.assertEqual(old_session.state, "recorded")
        self.assertEqual(old_session.stopped_at, current_repair.repair_labor_session_ids.started_at)
        self.assertEqual(old_session.timesheet_id.sudo().company_id, other_company)

    def test_switch_holds_failed_posting_and_starts_the_new_timer(self) -> None:
        old_session = self.repair_as_mechanic._start_repair_labor()
        old_session.sudo().started_at = fields.Datetime.subtract(fields.Datetime.now(), hours=1)
        next_repair = self.env["repair.order"].create({"state": "confirmed"}).with_user(self.mechanic)
        with (
            mute_logger("odoo.addons.repair_labor_timer.models.repair_labor_session"),
            patch.object(type(old_session), "_record_timesheet", side_effect=UserError("Posting failed")),
        ):
            new_session = next_repair._start_repair_labor()
        self.assertEqual(old_session.state, "held")
        self.assertFalse(old_session.timesheet_id)
        self.assertEqual(old_session.stopped_at, new_session.started_at)
        self.assertEqual(new_session.state, "running")

    def test_switch_holds_overlong_time_and_time_on_cancelled_repairs(self) -> None:
        next_repair = self.env["repair.order"].create({"state": "confirmed"}).with_user(self.mechanic)
        for state, hours in (("confirmed", MAX_SESSION_HOURS + 1), ("cancel", 1)):
            with self.subTest(state=state):
                old_repair = self.env["repair.order"].create({"state": "confirmed"}).with_user(self.mechanic)
                old_session = old_repair._start_repair_labor()
                old_session.sudo().started_at = fields.Datetime.subtract(fields.Datetime.now(), hours=hours)
                old_repair.state = state

                new_session = next_repair._start_repair_labor()

                self.assertEqual(old_session.state, "held")
                self.assertEqual(old_session.stopped_at, new_session.started_at)
                self.assertEqual(new_session.state, "running")

    def test_workflow_can_start_and_stop_a_draft_repair(self) -> None:
        draft = self.env["repair.order"].create({}).with_user(self.mechanic)
        with self.assertRaises(UserError):
            draft.action_start_repair_labor()
        self.assertFalse(draft.repair_labor_session_ids)

        session = draft._start_repair_labor()
        self.assertEqual(draft._start_repair_labor(), session)
        self.assertFalse(session.env.su)
        session.sudo().started_at = fields.Datetime.subtract(fields.Datetime.now(), hours=1)
        self.assertEqual(draft._stop_repair_labor(), session)
        self.assertEqual(session.state, "recorded")
        self.assertFalse(draft._stop_repair_labor())

    def test_stopping_an_old_session_leaves_newer_timers_running(self) -> None:
        original_repair = self.repair_as_mechanic
        other_repair = self.env["repair.order"].create({"state": "confirmed"}).with_user(self.mechanic)
        original_session = original_repair._start_repair_labor()
        other_session = other_repair._start_repair_labor()
        original_stop = original_session.stopped_at

        self.assertTrue(original_stop)
        self.assertFalse(original_repair._stop_repair_labor(session=original_session))
        self.assertFalse(other_session.stopped_at)

        replacement = original_repair._start_repair_labor()
        self.assertNotEqual(original_session, replacement)
        with patch.object(fields.Datetime, "now", return_value=fields.Datetime.add(original_stop, hours=1)):
            self.assertFalse(original_repair._stop_repair_labor(session=original_session))
            self.assertEqual(original_session.stopped_at, original_stop)
            self.assertFalse(replacement.stopped_at)
            self.assertEqual(original_repair._stop_repair_labor(session=replacement), replacement)
            self.assertTrue(replacement.stopped_at)
            self.assertFalse(original_repair._stop_repair_labor(session=replacement))

    def test_workflow_cannot_start_a_finished_or_cancelled_repair(self) -> None:
        for state in ("done", "cancel"):
            repair = self.env["repair.order"].create({"state": state}).with_user(self.mechanic)
            with self.subTest(state=state), self.assertRaises(UserError):
                repair._start_repair_labor()
            self.assertFalse(repair.repair_labor_session_ids)

    def test_stale_start_requests_retry_the_one_running_timer_conflict(self) -> None:
        winner = self.repair_as_mechanic._start_repair_labor()
        next_repair = self.env["repair.order"].create({"state": "confirmed"}).with_user(self.mechanic)
        for repair in (self.repair_as_mechanic, next_repair):
            with (
                self.subTest(repair=repair),
                mute_logger("odoo.sql_db"),
                patch.object(type(repair), "_running_repair_labor", return_value=winner.browse().sudo()),
                self.assertRaises(ConcurrencyError),
            ):
                repair.action_start_repair_labor()
            self.assertEqual(winner.state, "running")
        self.assertEqual(self.repair_as_mechanic._start_repair_labor(), winner)
        next_repair.action_start_repair_labor()
        current = next_repair._running_repair_labor()
        self.assertEqual(current.repair_order_id, next_repair)
        self.assertEqual(winner.stopped_at, current.started_at)
