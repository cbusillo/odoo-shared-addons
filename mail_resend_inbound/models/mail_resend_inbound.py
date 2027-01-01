from __future__ import annotations

import email.policy
import logging
from datetime import timedelta
from email.parser import BytesHeaderParser

import odoo
from odoo import api, fields, models
from odoo.addons.mail_resend_inbound import resend_api
from odoo.fields import Domain
from odoo.tools import email_normalize_all
from odoo.tools.binary import BinaryBytes

_logger = logging.getLogger(__name__)

PROCESS_CRON = "mail_resend_inbound.ir_cron_process_received"
ATTENTION_ACTIVITY = "mail_resend_inbound.mail_activity_type_attention"
CATCH_UP_MARK = "mail_resend_inbound.caught_up_to"
NO_ROUTE_ERROR_START = "No possible route found"
PROBLEM_STATES = ("no_address", "rejected", "failed")
TRY_LIMIT = 6
FIRST_RETRY_DELAY = timedelta(minutes=5)
CATCH_UP_OVERLAP = timedelta(days=2)
CATCH_UP_ALERT_AFTER = timedelta(days=3)


class MailResendInbound(models.Model):
    _name = "mail.resend.inbound"
    _description = "Received Email"
    _inherit = ("mail.thread", "mail.activity.mixin")
    _order = "id desc"

    name = fields.Char("Subject", readonly=True)
    sender = fields.Char("From", readonly=True)
    resend_id = fields.Char("Resend ID", readonly=True, copy=False)
    original = fields.Binary("Original Message", copy=False)
    original_filename = fields.Char(copy=False)
    delivered_to = fields.Char(readonly=True)
    spf = fields.Char("SPF", readonly=True)
    dkim = fields.Char("DKIM", readonly=True)
    dmarc = fields.Char("DMARC", readonly=True)
    state = fields.Selection(
        [
            ("waiting", "Waiting"),
            ("done", "Done"),
            ("no_address", "No Address"),
            ("rejected", "Not Accepted by Odoo"),
            ("failed", "Failed"),
        ],
        default="waiting",
        required=True,
        readonly=True,
        index=True,
    )
    tries = fields.Integer(readonly=True, copy=False)
    next_try = fields.Datetime(readonly=True, copy=False)
    handed_to_odoo = fields.Boolean(readonly=True, copy=False)
    error = fields.Text(readonly=True, copy=False)
    result = fields.Reference(selection="_selection_result", string="Created or Updated", readonly=True, copy=False)

    _resend_id_uniq = models.Constraint("unique (resend_id)", "This received email is already saved.")

    @api.model
    def _selection_result(self) -> list[tuple[str, str]]:
        return [(model.model, model.name) for model in self.env["ir.model"].sudo().search([("is_mail_thread", "=", True)])]

    @api.depends("name", "resend_id")
    def _compute_display_name(self) -> None:
        for row in self:
            row.display_name = row.name or row.resend_id or self.env._("Uploaded message")

    @api.model_create_multi
    def create(self, vals_list: list["odoo.values.mail_resend_inbound"]) -> "odoo.model.mail_resend_inbound":
        rows = super().create(vals_list)
        if rows:
            cron: "odoo.model.ir_cron" = self.env.ref(PROCESS_CRON).sudo()
            cron._trigger()
        return rows

    def action_process(self) -> bool:
        self.check_access("write")
        rows = self.filtered(lambda row: row.state != "done")
        rows.write({"state": "waiting", "tries": 0, "next_try": False, "error": False})
        if rows:
            rows.with_user(self.env.ref("base.user_root"))._process_waiting()
        return True

    @api.model
    def _add_missing(self, resend_ids: list[str]) -> None:
        known = set(self.search([("resend_id", "in", resend_ids)]).mapped("resend_id"))
        new_rows = [{"resend_id": resend_id} for resend_id in dict.fromkeys(resend_ids) if resend_id not in known]
        self.with_context(tracking_disable=True).create(new_rows)

    @api.model
    def _catch_up(self) -> None:
        if not resend_api.is_live(self.env):
            return
        parameters = self.env["ir.config_parameter"].sudo()
        started = fields.Datetime.now()
        mark = fields.Datetime.to_datetime(parameters.get_str(CATCH_UP_MARK) or None)
        cron = self.env["ir.cron"]
        try:
            for resend_ids in resend_api.received_email_ids(mark and mark - CATCH_UP_OVERLAP):
                self._add_missing(resend_ids)
                cron._commit_progress()
        except Exception as error:
            cron._rollback_progress()
            _logger.warning("The Resend catch-up did not finish: %s", error, exc_info=True)
            if not mark or mark < started - CATCH_UP_ALERT_AFTER:
                note = self.env._("Odoo cannot list the email Resend received. Check the Resend API key and the server log.")
                self._raise_alert(self.env.company.partner_id, note)
            return
        parameters.set_str(CATCH_UP_MARK, started)

    @api.model
    def _process_waiting(self) -> None:
        due = ["|", ("next_try", "=", False), ("next_try", "<=", fields.Datetime.now())]
        domain = Domain([("state", "=", "waiting"), *due])
        if self:
            domain &= Domain([("id", "in", self.ids)])
        if not resend_api.is_live(self.env):
            domain &= Domain([("resend_id", "=", False)])
        rows = self.search(domain, order="next_try nulls first, id")
        cron = self.env["ir.cron"]
        cron._commit_progress(remaining=len(rows))
        for row in rows:
            row._process()
            if not cron._commit_progress(1):
                break

    def _process(self) -> None:
        self.ensure_one()
        if self.tries >= TRY_LIMIT:
            self._finish({"state": "failed"})
            return
        cron = self.env["ir.cron"]
        self.write({"tries": self.tries + 1, "next_try": fields.Datetime.now() + FIRST_RETRY_DELAY * 3**self.tries})
        cron._commit_progress()
        try:
            if not self.original:
                self._fetch_original()
                cron._commit_progress()
            handed_over_before = self.handed_to_odoo
            self.write({"handed_to_odoo": True, **self._read_headers()})
            cron._commit_progress()
            if not self.try_lock_for_update().filtered_domain([("state", "=", "waiting")]):
                return
            outcome = self._hand_to_odoo(handed_over_before=handed_over_before)
        except Exception as error:
            cron._rollback_progress()
            _logger.warning("Received email %s was not delivered on try %s", self.id, self.tries, exc_info=True)
            outcome = self._outcome_of(error)
        self._finish(outcome)

    def _read_headers(self) -> dict:
        headers = BytesHeaderParser(policy=email.policy.default).parsebytes(self.original.content)
        return {"name": str(headers.get("Subject", "")), "sender": str(headers.get("From", ""))}

    def _fetch_original(self) -> None:
        received = resend_api.received_email(self.resend_id)
        if not received.get("raw"):
            message = "Resend does not have the original message available"
            raise ValueError(message)
        checks = received.get("authentication") or {}
        recipients = [address for key in ("received_for", "to", "bcc") for address in received.get(key) or []]
        self.write(
            {
                "original": BinaryBytes(resend_api.download(received["raw"]["download_url"])),
                "original_filename": f"{self.resend_id}.eml",
                "delivered_to": ",".join(dict.fromkeys(email_normalize_all(",".join(recipients)))),
                "spf": checks.get("spf"),
                "dkim": checks.get("dkim"),
                "dmarc": checks.get("dmarc"),
            }
        )

    def _hand_to_odoo(self, *, handed_over_before: bool) -> dict:
        recipients = [address for address in (self.delivered_to or "").split(",") if address]
        aliases = self.env["mail.alias.domain"].sudo()._find_aliases(recipients)
        envelope = "".join(f"Delivered-To: {address}\r\n" for address in aliases)
        gateway = self.env["mail.thread"].with_context(mail_resend_inbound_handed_over_before=handed_over_before)
        # noinspection PyTypeChecker
        record = gateway.message_process(None, envelope.encode() + self.original.content)
        if not record:
            return {"state": "rejected", "error": False}
        return {"state": "done", "error": False, "result": record}

    def _outcome_of(self, error: Exception) -> dict:
        if isinstance(error, ValueError) and str(error).startswith(NO_ROUTE_ERROR_START):
            return {"state": "no_address", "error": str(error)}
        state = "failed" if self.tries >= TRY_LIMIT else "waiting"
        return {"state": state, "error": f"{type(error).__name__}: {error}"}

    def _finish(self, outcome: dict) -> None:
        self.write(outcome)
        if self.state not in PROBLEM_STATES:
            return
        cron = self.env["ir.cron"]
        cron._commit_progress()
        try:
            self._raise_alert(self, self.env._("Open Received Email and filter on Needs Attention."))
        except Exception as error:
            cron._rollback_progress()
            _logger.exception("No alert could be raised for received email %s (%s)", self.id, type(error).__name__)

    @api.model
    def _raise_alert(self, record: "odoo.model.res_partner | odoo.model.mail_resend_inbound", note: str) -> None:
        users = self._attention_users()
        activity_type = self.env.ref(ATTENTION_ACTIVITY)
        open_alerts = Domain(
            [("activity_type_id", "=", activity_type.id), ("res_model", "=", record._name), ("user_id", "in", users.ids)]
        )
        if not self.env["mail.activity"].search_count(open_alerts, limit=1):
            record.activity_schedule(ATTENTION_ACTIVITY, note=note, user_id=users[:1].id)

    @api.model
    def _attention_users(self) -> "odoo.model.res_users":
        members = self.env.ref("base.group_system").all_user_ids
        administrators = members.filtered(lambda user: user.active and not user.share)
        return administrators.sorted(lambda user: user.login_date or user.create_date, reverse=True)
