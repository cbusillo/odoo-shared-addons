from ast import literal_eval
from typing import Literal

import odoo
from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, new_test_user, tagged
from odoo.tools import convert_file


@tagged("post_install", "-at_install")
class TestStaffGuides(TransactionCase):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.read_user = new_test_user(
            cls.env, login="staff_guides_reader", groups="base.group_user,document_knowledge.group_document_user"
        )
        cls.proposer = new_test_user(
            cls.env, login="staff_guides_proposer", groups="base.group_user,document_page.group_document_editor"
        )
        cls.approver = new_test_user(
            cls.env,
            login="staff_guides_approver",
            groups="base.group_user,document_page_approval.group_document_approver_user",
            email="approver@example.test",
        )
        cls.other_approver = new_test_user(
            cls.env,
            login="staff_guides_other_approver",
            groups="base.group_user,document_page_approval.group_document_approver_user",
        )
        cls.approver_group = cls.env["res.groups"].create({"name": "Training approver", "user_ids": [Command.link(cls.approver.id)]})
        cls._load_seed("init")
        cls.category = cls.env.ref("staff_guides.test_training_category")
        cls.guide = cls.env.ref("staff_guides.test_training_guide")

    @classmethod
    def _load_seed(cls, mode: Literal["init", "update"]) -> None:
        convert_file(cls.env, "staff_guides", "tests/seed_guides.xml", {}, mode=mode, noupdate=True)

    def _enable_approvals(self) -> None:
        self.category.write({"staff_guides_category": True, "approval_required": True, "approver_gid": self.approver_group.id})

    def _request(self, content: str) -> "odoo.model.document_page_history":
        return self.env["document.page.history"].with_user(self.proposer).create([{"page_id": self.guide.id, "content": content}])

    def test_pending_revision_is_private_and_proposer_cannot_publish(self) -> None:
        self._enable_approvals()
        original = self.guide.content
        self.guide.with_user(self.proposer).write({"content": "<p>Pending text</p>"})
        proposal = (
            self.env["document.page.history"]
            .with_user(self.proposer)
            .search([("page_id", "=", self.guide.id), ("state", "=", "to approve")])
        )
        self.assertEqual(proposal.content, "<p>Pending text</p>")

        self.assertEqual(self.guide.with_user(self.read_user).content, original)
        with self.assertRaises(AccessError):
            proposal.with_user(self.read_user).read(["content"])
        with self.assertRaises(AccessError):
            proposal.action_approve()
        with self.assertRaises(AccessError):
            proposal.write({"state": "approved"})
        with self.assertRaises(AccessError):
            self.guide.with_user(self.proposer).write({"name": "Unapproved title"})
        with self.assertRaises(AccessError):
            self.guide.history_head.with_user(self.proposer).write({"content": "<p>Direct revision edit</p>"})
        self.assertEqual(self.guide.with_user(self.read_user).content, original)

    def test_approver_approves_rejects_and_restores_as_new_revision(self) -> None:
        self._enable_approvals()
        original = self.guide.history_head
        approved = self._request("<p>Approved text</p>")
        approved.action_to_approve()
        approved.with_user(self.approver).action_approve()
        self.assertEqual(self.guide.with_user(self.read_user).content, approved.content)
        self.assertEqual(approved.approved_uid, self.approver)

        rejected = self._request("<p>Rejected text</p>")
        rejected.action_to_approve()
        rejected.with_user(self.approver).action_cancel()
        self.assertEqual(rejected.state, "cancelled")
        self.assertEqual(self.guide.with_user(self.read_user).content, approved.content)

        restored = (
            self.env["document.page.history"]
            .with_user(self.approver)
            .create([{"page_id": self.guide.id, "content": original.content, "summary": "Restore earlier version"}])
        )
        restored.action_approve()
        self.assertEqual(self.guide.with_user(self.read_user).content, original.content)
        self.assertEqual(self.guide.history_head, restored)
        self.assertEqual(set(self.guide.history_ids.ids), {original.id, approved.id, restored.id})

    def test_other_oca_approver_cannot_decide_staff_guide_requests(self) -> None:
        self._enable_approvals()
        proposal = self._request("<p>Pending text</p>")
        proposal.action_to_approve()
        with self.assertRaises(AccessError):
            proposal.with_user(self.other_approver).action_approve()
        with self.assertRaises(AccessError):
            proposal.with_user(self.other_approver).action_cancel()
        with self.assertRaises(AccessError):
            self.guide.with_user(self.other_approver).write({"name": "Unapproved title"})

    def test_staff_menu_lists_published_guides_and_omits_later_seeds_pending_approval(self) -> None:
        self._enable_approvals()
        seeded_guide = self.env["document.page"].create(
            [{"name": "Guide B", "parent_id": self.category.id, "content": "<p>New guide seed</p>"}]
        )
        action = self.env.ref("staff_guides.action_staff_guides")
        guides = self.env["document.page"].with_user(self.read_user).search(literal_eval(action.domain))
        self.assertIn(self.guide, guides)
        self.assertNotIn(self.category, guides)
        self.assertNotIn(seeded_guide, guides)
        proposal = self.env["document.page.history"].search([("page_id", "=", seeded_guide.id)])
        proposal.with_user(self.approver).action_approve()
        self.assertIn(seeded_guide, guides.search(literal_eval(action.domain)))

    def test_editing_an_ordinary_knowledge_page_keeps_oca_behavior(self) -> None:
        page = self.env["document.page"].with_user(self.proposer).create([{"name": "General Knowledge"}])
        page.write({"name": "Renamed Knowledge page", "content": "<p>Published immediately</p>"})
        reader_page = page.with_user(self.read_user)
        self.assertEqual(reader_page.name, "Renamed Knowledge page")
        self.assertEqual(reader_page.content, "<p>Published immediately</p>")
