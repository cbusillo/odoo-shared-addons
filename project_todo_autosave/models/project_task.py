import re

from odoo import models
from odoo.addons.html_editor.tools import diverging_history_regex
from odoo.exceptions import UserError


def _get_editor_commits(description: str | bool) -> list[str]:
    match = re.search(diverging_history_regex, description or "")
    return match[1].split(",") if match else []


class ProjectTask(models.Model):
    _inherit = "project.task"

    def write(self: "odoo.model.project_task", vals: "odoo.values.project_task") -> bool:
        if "description" not in vals:
            return super().write(vals)
        if "todo_description_revision" in self.env.context:
            self._check_todo_description_revision(vals["description"])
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

    def _check_todo_description_revision(self: "odoo.model.project_task", description: str | bool) -> None:
        self.ensure_one()
        self.check_access("write")
        self.lock_for_update(allow_referencing=True)
        self.invalidate_recordset(["description", "html_field_history"])
        if self._get_description_revision() == self.env.context["todo_description_revision"]:
            return

        server_commits = _get_editor_commits(self.description)
        if server_commits:
            latest_commit = server_commits[-1]
            if latest_commit != self.env.context.get("todo_description_commit") and latest_commit in _get_editor_commits(
                description
            ):
                return

        raise UserError(
            self.env._("This To-Do changed elsewhere. Your edits are still in this tab. Copy them before reloading the card.")
        )
