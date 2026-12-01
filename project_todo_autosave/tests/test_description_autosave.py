import json

from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged
from odoo.tools import file_open


@tagged("post_install", "-at_install")
class TestDescriptionAutosave(HttpCase):
    def test_saves_description_while_editor_stays_focused(self) -> None:
        staff = new_test_user(self.env, login="todo-autosave-staff")
        task = self.env["project.task"].create(
            {
                "name": "Autosave checklist",
                "description": '<ul class="o_checklist"><li>Inspect stock</li></ul><p>Notes:</p>',
                "user_ids": [Command.set(staff.ids)],
            }
        )
        editor = '.o_todo_form_view [name="description"] [contenteditable=true]'
        with file_open("project_todo_autosave/tests/description_autosave.js") as script:
            code = f"({script.read()})({task.id}, {json.dumps(editor)});"
        self.browser_js(
            f"/odoo/to-do/{task.id}",
            code,
            ready=f"Boolean(document.querySelector({json.dumps(editor)}))",
            login=staff.login,
        )


class TestDescriptionRevision(TransactionCase):
    def test_rejects_stale_description_after_agent_reuses_editor_commit(self) -> None:
        staff = new_test_user(self.env, login="todo-description-staff")
        agent = new_test_user(self.env, login="todo-description-agent")
        original = '<p data-last-history-commits="123">Checklist</p>'
        task = self.env["project.task"].create(
            {"name": "Concurrent To-Do", "description": original, "user_ids": [Command.set((staff | agent).ids)]}
        )
        stored_revisions = (task.html_field_history_metadata or {}).get("description", [])
        original_revision = stored_revisions[0]["revision_id"] if stored_revisions else 0
        peer_description = '<p data-last-history-commits="123,456">Peer finding</p>'
        task.with_user(agent).with_context(todo_description_revision=original_revision).write({"description": peer_description})

        agent_description = f"{task.description}<p>Agent's finding</p>"
        task.with_user(agent).write({"description": agent_description})

        staff_description = '<p data-last-history-commits="123,456,789">Staff finding</p>'
        stale_task = task.with_user(staff).with_context(todo_description_revision=original_revision)
        with self.assertRaises(UserError):
            stale_task.write({"description": staff_description})

        self.assertEqual(task.description, agent_description)
