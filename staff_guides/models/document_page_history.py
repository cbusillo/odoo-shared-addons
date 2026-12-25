from typing import Literal

import odoo
from odoo import api, models
from odoo.exceptions import AccessError

_APPROVAL_ACTION = object()
_APPROVAL_FIELDS = frozenset({"state", "approved_date", "approved_uid"})


class DocumentPageHistory(models.Model):
    _inherit = "document.page.history"

    @api.model_create_multi
    def create(self, vals_list: list["odoo.values.document_page_history"]) -> "odoo.model.document_page_history":
        defaults = self.default_get(["page_id", "company_id", *_APPROVAL_FIELDS])
        for vals in vals_list:
            values = defaults | vals
            page = self.env["document.page"].sudo().browse(values.get("page_id") or 0)
            if page and page.staff_guides_root_id:
                if values.get("state", "draft") != "draft" or values.get("approved_date") or values.get("approved_uid"):
                    raise AccessError(self.env._("Staff guide change requests must start as drafts."))
                if values.get("company_id"):
                    raise AccessError(self.env._("A staff guide revision uses its page company."))
                page.with_env(self.env).check_access("read")
        return super().create(vals_list)

    def write(self, vals: "odoo.values.document_page_history") -> Literal[True]:
        if not self.env.su:
            guides = self.sudo().filtered("page_id.staff_guides_root_id")
            target = self.env["document.page"].sudo().browse(vals.get("page_id") or 0)
            if guides and "company_id" in vals:
                raise AccessError(self.env._("A staff guide revision uses its page company."))
            if "page_id" in vals and (guides or target.staff_guides_root_id):
                raise AccessError(self.env._("A staff guide change request cannot be moved to a different page."))
            if (
                guides
                and _APPROVAL_FIELDS.intersection(vals)
                and self.env.context.get("staff_guides_approval_action") is not _APPROVAL_ACTION
            ):
                raise AccessError(self.env._("Use the staff guide approval actions to change revision status."))
            if {"name", "summary", "content"}.intersection(vals) and any(revision.state != "draft" for revision in guides):
                raise AccessError(self.env._("Only draft staff guide revisions can be edited."))
        return super().write(vals)

    def action_approve(self) -> None:
        self._check_staff_guides_action(approver_only=True)
        super(DocumentPageHistory, self._in_staff_guides_approval_action()).action_approve()

    def action_to_approve(self) -> None:
        self._check_staff_guides_action()
        super(DocumentPageHistory, self._in_staff_guides_approval_action()).action_to_approve()

    def action_cancel(self) -> None:
        self._check_staff_guides_action()
        super(DocumentPageHistory, self._in_staff_guides_approval_action()).action_cancel()

    def action_draft(self) -> None:
        self._check_staff_guides_action()
        super(DocumentPageHistory, self._in_staff_guides_approval_action()).action_draft()

    def _in_staff_guides_approval_action(self) -> "odoo.model.document_page_history":
        return self.with_context(staff_guides_approval_action=_APPROVAL_ACTION)

    def _check_staff_guides_action(self, *, approver_only: bool = False) -> None:
        guides = self.sudo().filtered("page_id.staff_guides_root_id").with_env(self.env)
        if not guides:
            return

        guides.check_access("write")
        for revision in guides.sudo():
            if revision.state != "approved":
                if revision.page_id.can_user_approve_this_page(self.env.user):
                    continue
                if not approver_only and revision.create_uid.id == self.env.uid:
                    continue
            raise AccessError(self.env._("You cannot change the status of this staff guide revision."))
