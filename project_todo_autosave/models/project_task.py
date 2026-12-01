from odoo import models
from odoo.exceptions import ConcurrencyError, UserError


class ProjectTask(models.Model):
    _inherit = "project.task"

    def write(self: "odoo.model.project_task", vals: "odoo.values.project_task") -> bool:
        if "description" not in vals:
            return super().write(vals)
        if "todo_description_revision" in self.env.context:
            self._check_todo_description_revision()
            return super().write(vals)
        updated = super().write(vals)
        if updated:
            for todo in self.filtered(lambda task: not task.project_id):
                todo._notify_external_description_write()
        return updated

    def _get_description_revision(self: "odoo.model.project_task") -> int:
        revisions = (self.html_field_history or {}).get("description", [])
        return revisions[0]["revision_id"] if revisions else 0

    def _notify_external_description_write(self: "odoo.model.project_task") -> None:
        self.env["bus.bus"]._sendone(
            (self.env.cr.dbname, "editor_collaboration", self._name, "description", self.id),
            "todo_description_updated",
            {"id": self.id, "revision": self._get_description_revision()},
        )

    def _check_todo_description_revision(self: "odoo.model.project_task") -> None:
        self.ensure_one()
        self.check_access("write")
        if not self.try_lock_for_update(allow_referencing=True):
            raise ConcurrencyError("The To-Do is being saved")
        self.invalidate_recordset(["html_field_history"])
        if self._get_description_revision() == self.env.context["todo_description_revision"]:
            return

        raise UserError(
            self.env._("This To-Do changed elsewhere. Your edits are still in this tab. Copy them before reloading the card.")
        )
