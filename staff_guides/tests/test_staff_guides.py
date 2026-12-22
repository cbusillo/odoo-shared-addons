from ast import literal_eval

import odoo
from odoo import Command
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import Form, TransactionCase, new_test_user, tagged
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
        convert_file(cls.env, "staff_guides", "tests/seed_guides.xml", {}, mode="init", noupdate=True)
        cls.category = cls.env.ref("staff_guides.test_training_category")
        cls.guide = cls.env.ref("staff_guides.test_training_guide")

    def _enable_approvals(self) -> None:
        self.category.write({"staff_guides_category": True, "approval_required": True, "approver_gid": self.approver_group.id})

    def _request(self, content: str) -> "odoo.model.document_page_history":
        return self.env["document.page.history"].with_user(self.proposer).create([{"page_id": self.guide.id, "content": content}])

    def test_pending_revision_is_private_and_proposer_cannot_publish(self) -> None:
        self.guide.history_head.summary = "Older revision summary"
        self._enable_approvals()
        original = self.guide.content
        with Form(self.guide.with_user(self.proposer), view="document_page.view_wiki_form") as guide_form:
            guide_form.content = "<p>Pending text</p>"
        proposal = (
            self.env["document.page.history"]
            .with_user(self.proposer)
            .search([("page_id", "=", self.guide.id), ("state", "=", "to approve")])
        )
        self.assertEqual(proposal.content, "<p>Pending text</p>")
        self.assertFalse(proposal.summary)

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
        menu = self.env.ref("staff_guides.menu_staff_guides").with_user(self.read_user)
        self.assertIn(menu.id, menu._visible_menu_ids())
        action = self.env.ref("staff_guides.action_staff_guides")
        self.assertEqual(menu.action, action)
        guides = self.env["document.page"].with_user(self.read_user).search(literal_eval(action.domain))
        self.assertIn(self.guide, guides)
        self.assertNotIn(self.category, guides)
        self.assertNotIn(seeded_guide, guides)
        proposal = self.env["document.page.history"].search([("page_id", "=", seeded_guide.id)])
        proposal.with_user(self.approver).action_approve()
        self.assertIn(seeded_guide, guides.search(literal_eval(action.domain)))

    def test_editing_an_ordinary_knowledge_page_keeps_oca_behavior(self) -> None:
        page = self.env["document.page"].with_user(self.proposer).create([{"name": "General Knowledge"}])
        page.write({"name": "Renamed Knowledge page", "content": "<p>Published immediately</p>", "parent_id": self.category.id})
        reader_page = page.with_user(self.read_user)
        self.assertEqual(reader_page.name, "Renamed Knowledge page")
        self.assertEqual(reader_page.content, "<p>Published immediately</p>")

    def test_guide_membership_is_derived_from_an_approved_category(self) -> None:
        self._enable_approvals()
        ordinary_page = self.env["document.page"].with_user(self.proposer).create([{"name": "Ordinary page"}])
        with self.assertRaises(AccessError):
            ordinary_page.write({"staff_guides_root_id": self.category.id})
        with self.assertRaises(AccessError):
            ordinary_page.write({"parent_id": self.category.id})
        with self.assertRaises(ValidationError), self.cr.savepoint():
            self.category.write({"approval_required": False})
