import json

from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged
from odoo.tools import file_open, mute_logger


@tagged("post_install", "-at_install")
class TestDescriptionAutosave(HttpCase):
    def test_saves_description_while_editor_stays_focused(self) -> None:
        self._check_description_in_browser("focused")

    @mute_logger("odoo.http")
    def test_edit_after_rejected_autosave_warns_again(self) -> None:
        self._check_description_in_browser("rejected")

    def test_unload_queues_native_urgent_save(self) -> None:
        self._check_description_in_browser("urgent")

    @mute_logger("odoo.http")
    def test_stale_urgent_save_keeps_the_draft_pending_if_the_tab_stays_open(self) -> None:
        self._check_description_in_browser("urgent_stale")

    @mute_logger("odoo.http")
    def test_earlier_autosave_response_keeps_the_newer_draft_after_staying(self) -> None:
        self._check_description_in_browser("urgent_overlap")

    def _check_description_in_browser(self, scenario: str) -> None:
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
            code = f"({script.read()})({task.id}, {json.dumps(editor)}, {json.dumps(scenario)});"
        self.browser_js(
            f"/odoo/to-do/{task.id}",
            code,
            ready=f"Boolean(document.querySelector({json.dumps(editor)}))",
            login=staff.login,
        )


class TestDescriptionRevision(TransactionCase):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.staff = new_test_user(cls.env, login="todo-description-staff")
        cls.agent = new_test_user(cls.env, login="todo-description-agent")
        cls.task = cls.env["project.task"].create(
            {
                "name": "Concurrent To-Do",
                "description": '<p data-last-history-commits="123">Checklist</p>',
                "user_ids": [Command.set((cls.staff | cls.agent).ids)],
            }
        )
        revisions = (cls.task.html_field_history_metadata or {}).get("description", [])
        cls.original_revision = revisions[0]["revision_id"] if revisions else 0

    def _save_peer_step(self) -> None:
        self.task.with_user(self.agent).with_context(
            todo_description_revision=self.original_revision, todo_description_editor=True
        ).write({"description": '<p data-last-history-commits="123,456">Peer finding</p>'})

    def test_rejects_stale_description_after_agent_reuses_editor_commit(self) -> None:
        self._save_peer_step()
        agent_description = f"{self.task.description}<p>Agent's finding</p>"
        current_revision = self.task.html_field_history_metadata["description"][0]["revision_id"]
        self.task.with_user(self.agent).with_context(todo_description_revision=current_revision).write(
            {"description": agent_description}
        )

        staff_description = '<p data-last-history-commits="123,456,789">Peer and staff findings</p>'
        stale_task = self.task.with_user(self.staff).with_context(
            todo_description_revision=self.original_revision, todo_description_editor=True
        )
        with self.assertRaises(UserError):
            stale_task.write({"description": staff_description})

        self.assertEqual(self.task.description, agent_description)

    def test_native_peer_history_can_save_after_another_editor_saved(self) -> None:
        self._save_peer_step()
        combined_text = "Peer and staff findings"
        staff_description = f'<p data-last-history-commits="123,456,789">{combined_text}</p>'
        staff_task = self.task.with_user(self.staff).with_context(
            todo_description_revision=self.original_revision, todo_description_editor=True
        )
        staff_task.write({"description": staff_description})
        self.assertIn(combined_text, self.task.description)

    def test_rejects_stale_agent_with_compatible_editor_history(self) -> None:
        staff_description = '<ul data-last-history-commits="123" class="o_checklist"><li class="o_checked">Checklist</li></ul>'
        self.task.with_user(self.staff).with_context(
            todo_description_revision=self.original_revision, todo_description_editor=True
        ).write({"description": staff_description})

        stale_task = self.task.with_user(self.agent).with_context(todo_description_revision=self.original_revision)
        with self.assertRaises(UserError):
            stale_task.write({"description": '<p data-last-history-commits="123">Older agent snapshot</p>'})

        self.assertIn("o_checked", self.task.description)
