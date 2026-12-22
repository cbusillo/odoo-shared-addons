from typing import Literal

import odoo
from odoo import api, fields, models
from odoo.exceptions import AccessError, ValidationError


class DocumentPage(models.Model):
    _inherit = "document.page"

    staff_guides_category = fields.Boolean(groups="document_page.group_document_manager")
    staff_guides_root_id = fields.Many2one(
        "document.page",
        compute="_compute_staff_guides_root_id",
        recursive=True,
        store=True,
        index=True,
    )

    @api.depends("staff_guides_category", "parent_id.staff_guides_root_id")
    def _compute_staff_guides_root_id(self) -> None:
        for page in self:
            page.staff_guides_root_id = page if page.staff_guides_category else page.parent_id.staff_guides_root_id

    @api.constrains("staff_guides_category", "type", "approval_required", "approver_gid", "parent_id")
    def _check_staff_guides_category(self) -> None:
        for page in self.filtered("staff_guides_category"):
            if page.type != "category" or page.parent_id or not page.approval_required or not page.approver_gid:
                raise ValidationError(
                    self.env._("Staff guides need a top-level category with approval enabled and an approver group.")
                )

    @api.model_create_multi
    def create(self, vals_list: list["odoo.values.document_page"]) -> "odoo.model.document_page":
        defaults = self.default_get(["parent_id"])
        parent_ids = {vals.get("parent_id", defaults.get("parent_id")) or 0 for vals in vals_list}
        self.browse(parent_ids - {0})._check_staff_guides_page_edit()
        return super().create(vals_list)

    def write(self, vals: "odoo.values.document_page") -> Literal[True]:
        if vals.keys() - {"content"}:
            self._check_staff_guides_page_edit()
            if vals.get("parent_id"):
                self.browse(vals["parent_id"])._check_staff_guides_page_edit()
        written = super().write(vals)
        if "content" in vals:
            self.sudo().filtered("staff_guides_root_id").invalidate_recordset(["content"])
        return written

    @api.ondelete(at_uninstall=False)
    def _check_staff_guides_page_deletion(self) -> None:
        self._check_staff_guides_page_edit()

    def _check_staff_guides_page_edit(self) -> None:
        if self.env.su:
            return
        for page in self.sudo().filtered("staff_guides_root_id"):
            if not page.can_user_approve_this_page(self.env.user):
                raise AccessError(self.env._("Use a change request to propose a staff guide edit."))
