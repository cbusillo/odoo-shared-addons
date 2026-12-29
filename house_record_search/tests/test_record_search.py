import json
from dataclasses import replace
from unittest.mock import patch

from odoo import Command, api
from odoo.addons.house_record_search.models import SearchKind
from odoo.models import BaseModel
from odoo.tests import HttpCase, TransactionCase, tagged
from odoo.tests.common import DEFAULT_SUCCESS_SIGNAL, new_test_user

PRODUCT_MODEL = "product.product"
ORDER_MODEL = "sale.order"


def _create_optional_fixture(env: api.Environment, model_name: str, values: dict) -> BaseModel:
    return env[model_name].create(values)


@tagged("-at_install", "post_install")
class TestRecordSearch(TransactionCase):
    def test_unreadable_kind_and_unselected_company_are_excluded(self) -> None:
        company = self.env["res.company"].create({"name": "Search Other Company"})
        user = new_test_user(
            self.env,
            login="search-staff",
            groups="base.group_user",
            company_ids=[Command.set([self.env.company.id, company.id])],
        )
        self.env["res.partner"].create({"name": "Visible Search Result"})
        self.env["res.partner"].create({"name": "Hidden Search Result", "company_id": company.id})
        search = self.env["house.record.search"].with_user(user).with_context(allowed_company_ids=[user.company_id.id])
        self.assertNotIn("orders", search._readable_kinds())
        self.assertEqual(search._find("orders", "123"), {})
        self.assertEqual(search._find("contacts", "Se"), {})
        names = [hit["name"] for hit in search._find("contacts", "Search Result")["hits"]]
        self.assertEqual(names, ["Visible Search Result"])

    def test_number_matching_and_open_before_closed_or_archived(self) -> None:
        if ORDER_MODEL not in self.env:
            self.skipTest("Sales is installed by the focused test add-on")
        active = _create_optional_fixture(self.env, PRODUCT_MODEL, {"name": "Search Part", "default_code": "M-001193"})
        archive = _create_optional_fixture(
            self.env, PRODUCT_MODEL, {"name": "Old Search Part", "default_code": "A-001193", "active": False}
        )
        customer = self.env["res.partner"].create({"name": "Archive Search Customer", "active": False})
        other = self.env["res.partner"].create({"name": "Current Search Customer"})
        base_values = {"partner_id": other.id}
        open_order = _create_optional_fixture(self.env, ORDER_MODEL, {**base_values, "name": "S01193"})
        cancelled = _create_optional_fixture(self.env, ORDER_MODEL, {**base_values, "name": "C-001193", "state": "cancel"})
        search = self.env["house.record.search"]
        for term in ("1193", "001193"):
            for kind, expected in (("products", [active.id, archive.id]), ("orders", [open_order.id, cancelled.id])):
                hits = search._find(kind, term)["hits"]
                self.assertEqual([hit["id"] for hit in hits], expected)
                self.assertTrue(all(hit["exact"] for hit in hits))
                self.assertEqual([bool(hit["status"]) for hit in hits], [False, True])
        hits = search._find("contacts", "Search Customer")["hits"]
        self.assertEqual([hit["id"] for hit in hits], [other.id, customer.id])
        self.assertTrue(hits[1]["status"])

    def test_dependent_addon_can_register_a_kind_and_reorder_an_existing_kind(self) -> None:
        search = self.env["house.record.search"]
        kinds = search._search_kinds()
        kinds["contacts"] = replace(kinds["contacts"], sequence=90)
        kinds["companies"] = SearchKind("res.company", "Companies", 5)
        company = self.env["res.company"].create({"name": "Search Fixture Company"})
        with patch.object(type(search), "_search_kinds", return_value=kinds):
            self.assertEqual(search._find("contacts", "company")["sequence"], 90)
            self.assertEqual([hit["id"] for hit in search._find("companies", company.name)["hits"]], [company.id])


@tagged("-at_install", "post_install")
class TestRecordSearchBrowser(HttpCase):
    def test_home_and_shortcut_open_records_and_exact_results_precede_partial(self) -> None:
        other = self.env["res.partner"].create({"name": "Searchproof Other", "phone": "+1 555-123-1234"})
        contact = self.env["res.partner"].create({"name": "Name Searchproof"})
        product_name = None
        if PRODUCT_MODEL in self.env:
            product_name = _create_optional_fixture(
                self.env, PRODUCT_MODEL, {"name": "Searchproof", "default_code": "SP-48277"}
            ).display_name
        self.browser_js(
            "/odoo",
            f"""(async () => {{
                async function waitFor(find) {{
                    const deadline = Date.now() + 15000;
                    do {{
                        const result = find();
                        if (result) return result;
                        await new Promise((resolve) => setTimeout(resolve, 50));
                    }} while (Date.now() < deadline);
                    throw new Error("Search did not reach the expected state");
                }}
                const palette = ".o_command_palette";
                const findRecord = (name) => [...document.querySelectorAll(".o_house_record_hit")]
                    .find((hit) => hit.textContent.trim() === name);
                const contactName = {json.dumps(contact.name)};
                const box = document.querySelector(".o_house_record_search");
                box.elements.recordSearch.value = "555123";
                box.requestSubmit();
                const otherName = {json.dumps(other.name)};
                await waitFor(() => findRecord(otherName));
                const query = document.querySelector(palette + " input");
                if (query.value !== "555123") throw new Error("Home did not pass its search to the palette");
                findRecord(otherName).click();
                const opened = (name) => document.querySelector(".o_form_view [name=name] input")?.value === name;
                await waitFor(() => opened(otherName));
                await waitFor(() => !document.querySelector(palette));
                document.activeElement.dispatchEvent(new KeyboardEvent("keydown", {{
                    key: "k", code: "KeyK", ctrlKey: true, bubbles: true,
                }}));
                const input = await waitFor(() => document.querySelector(palette + " input"));
                input.value = "Searchproof";
                input.dispatchEvent(new InputEvent("input", {{ bubbles: true }}));
                await waitFor(() => findRecord(otherName));
                const productName = {json.dumps(product_name)};
                if (productName) {{
                    await waitFor(() => findRecord(productName));
                    if (document.querySelector(".o_house_record_hit").textContent.trim() !== productName) {{
                        throw new Error("A partial record preceded the exact match");
                    }}
                }}
                const headings = [...document.querySelectorAll(palette + " .o_command_category > span")]
                    .map((heading) => heading.textContent.trim());
                if (new Set(headings).size !== headings.length) throw new Error("A kind is listed more than once");
                findRecord(contactName).click();
                await waitFor(() => !document.querySelector(palette) && opened(contactName));
                document.activeElement.dispatchEvent(new KeyboardEvent("keydown", {{
                    key: "k", code: "KeyK", ctrlKey: true, bubbles: true,
                }}));
                const again = await waitFor(() => document.querySelector(palette + " input"));
                again.value = "Searchproof Other";
                again.dispatchEvent(new InputEvent("input", {{ bubbles: true }}));
                await waitFor(() => findRecord(otherName));
                document.querySelector(".o_house_record_show_all").click();
                await waitFor(() => document.querySelector(".o_searchview_facet")?.textContent.includes("Searchproof Other"));
                await waitFor(() => document.querySelectorAll(".o_list_view .o_data_row").length === 1);
                console.log({json.dumps(DEFAULT_SUCCESS_SIGNAL)});
            }})()""",
            ready="Boolean(document.querySelector('.o_house_record_search'))",
            login="admin",
        )
