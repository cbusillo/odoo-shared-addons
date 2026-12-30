import json
from collections.abc import Callable
from unittest.mock import patch

from odoo.tests import HttpCase, tagged
from odoo.tests.common import ChromeBrowser, new_test_user
from odoo.tools import file_open


@tagged("-at_install", "post_install")
class TestHierarchyD3(HttpCase):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.reader = new_test_user(cls.env, login="chart-reader", context={"no_reset_password": True})
        cls.category = cls.env["res.partner.category"]
        cls.hierarchy_view = cls.env["ir.ui.view"].create(
            {
                "name": "Synthetic tag hierarchy",
                "model": cls.category._name,
                "arch": """
                    <hierarchy js_class="hierarchy_d3" child_field="child_ids" default_order="name">
                        <field name="name"/>
                        <field name="color" options="{'hierarchy_d3': 'color'}"/>
                        <templates>
                            <t t-name="hierarchy-box"><field name="name"/></t>
                        </templates>
                    </hierarchy>
                """,
            }
        )

        cls.search_view = cls.env["ir.ui.view"].create(
            {
                "name": "Synthetic tag search",
                "model": cls.category._name,
                "arch": """
                    <search>
                        <filter name="limes" string="Only limes" domain="[('name', '=', 'Limes')]"/>
                    </search>
                """,
            }
        )

    def open_chart(self, ids: list[int], check: str, case_data: dict[str, int], focus_id: int | None = None) -> None:
        action = self.env["ir.actions.act_window"].create(
            {
                "name": "Synthetic partner tags",
                "res_model": self.category._name,
                "view_mode": "hierarchy,form",
                "search_view_id": self.search_view.id,
                "domain": repr([("id", "in", ids)]),
                "context": repr({"hierarchy_res_id": focus_id}) if focus_id else "{}",
            }
        )
        self.env["ir.actions.act_window.view"].create(
            {"act_window_id": action.id, "view_mode": "hierarchy", "view_id": self.hierarchy_view.id}
        )
        with file_open("web_hierarchy_d3/tests/chart_checks.js") as script:
            code = f"({script.read()})({json.dumps(check)}, {json.dumps(case_data)});"
        path = f"/odoo/action-{action.id}"
        original_wait_code_ok = ChromeBrowser._wait_code_ok

        def verify_after_reload(
            browser: ChromeBrowser, source: str, timeout: int, error_checker: Callable[[str], bool] | None = None
        ) -> None:
            original_wait_code_ok(browser, source, timeout, error_checker=error_checker)
            if check != "behavior":
                return
            browser.navigate_to(f"{self.base_url()}{path}")
            self.assertTrue(
                browser._wait_ready(
                    f"""
                    const root = document.querySelector('[data-record-id="{case_data["root"]}"]');
                    const child = document.querySelector('[data-record-id="{case_data["child"]}"]');
                    Boolean(root && child && child.getBoundingClientRect().left > root.getBoundingClientRect().right)
                    """,
                    timeout=20,
                ),
                "The left to right layout did not survive a reload",
            )

        with patch.object(ChromeBrowser, "_wait_code_ok", verify_after_reload):
            self.browser_js(
                path,
                code,
                ready="Boolean(document.querySelector('.o_hierarchy_d3_canvas'))",
                login=self.reader.login,
            )

    def test_chart_uses_the_action_domain_and_record_rules(self) -> None:
        root, second, protected, excluded = self.category.create(
            [
                {"name": "Orchard"},
                {"name": "Workshop"},
                {"name": "Restricted synthetic tag"},
                {"name": "Outside the action"},
            ]
        )
        child, detached, inactive = self.category.create(
            [
                {"name": "Limes", "parent_id": root.id},
                {"name": "Accessible branch", "parent_id": protected.id},
                {"name": "Inactive chart tag", "active": False},
            ]
        )
        grandchild = self.category.create({"name": "Synthetic seedling", "parent_id": child.id})
        self.env["ir.access"].create(
            {
                "name": "Hide synthetic restricted tag",
                "model_id": self.env["ir.model"]._get_id(self.category._name),
                "operation": "r",
                "domain": repr([("id", "!=", protected.id)]),
            }
        )
        self.assertFalse(self.category.with_user(self.reader).search([("id", "=", protected.id)]))
        self.open_chart(
            (root | second | child | grandchild | detached | protected | inactive).ids,
            "behavior",
            {
                "root": root.id,
                "second": second.id,
                "child": child.id,
                "grandchild": grandchild.id,
                "detached": detached.id,
                "protected": protected.id,
                "excluded": excluded.id,
                "inactive": inactive.id,
            },
            focus_id=child.id,
        )

    def test_chart_reports_truncation_and_stable_order(self) -> None:
        tags = self.category.create([{"name": "Same name"} for _ in range(201)])
        self.open_chart(tags[:3].ids, "small", {"count": len(tags[:3])})
        tags[-2].parent_id = tags[1]
        self.open_chart(tags.ids, "limit", {"first": tags[0].id, "last": tags[-1].id, "manager": tags[1].id})
