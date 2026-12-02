import re
from typing import Literal

from odoo import fields, models
from odoo.addons.html_editor.tools import diverging_history_regex
from odoo.exceptions import ConcurrencyError, UserError


class ProjectTask(models.Model):
    _inherit = "project.task"

    todo_external_description_revision = fields.Integer(readonly=True, copy=False)

    def write(self: "odoo.model.project_task", vals: "odoo.values.project_task") -> Literal[True]:
        if "description" not in vals:
            return super().write(vals)

        expected_revision = self.env.context.get("todo_description_revision")
        has_editor_history = (
            self.env.context.get("todo_description_editor") is True
            and expected_revision is not None
            and bool(re.search(diverging_history_regex, vals["description"] or ""))
        )
        if expected_revision is not None:
            self._check_todo_description_revision(expected_revision, has_editor_history)
        if has_editor_history:
            return super().write(vals)

        todos = self.filtered(lambda task: not task.project_id)
        previous_revisions = {todo.id: todo._get_description_revision() for todo in todos}
        result = super().write(vals)
        for todo in todos:
            revision = todo._get_description_revision()
            if revision != previous_revisions[todo.id]:
                todo._record_external_description_revision(revision)
        return result

    def _get_description_revision(self: "odoo.model.project_task") -> int:
        revisions = (self.html_field_history or {}).get("description", [])
        return revisions[0]["revision_id"] if revisions else 0

    def _record_external_description_revision(self: "odoo.model.project_task", revision: int) -> None:
        self.todo_external_description_revision = revision
        self.env["bus.bus"]._sendone(
            (self.env.cr.dbname, "editor_collaboration", self._name, "description", self.id),
            "todo_description_updated",
            {"id": self.id, "revision": revision},
        )

    def _check_todo_description_revision(self: "odoo.model.project_task", expected_revision: int, has_editor_history: bool) -> None:
        self.ensure_one()
        self.check_access("write")
        if not self.try_lock_for_update(allow_referencing=True):
            raise ConcurrencyError(self.env._("This To-Do is being saved. Click Save to retry."))
        self.invalidate_recordset(["html_field_history", "todo_external_description_revision"])
        revision = self._get_description_revision()
        if expected_revision == revision:
            return
        if has_editor_history and self.todo_external_description_revision <= expected_revision < revision:
            return
        raise UserError(
            self.env._("This To-Do changed elsewhere. Your edits are still in this tab. Copy them before reloading the card.")
        )
