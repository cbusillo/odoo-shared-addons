import json
from dataclasses import replace
from typing import Any
from unittest.mock import patch

from odoo import Command, api, fields
from odoo.addons.house_record_search.models import SearchKind
from odoo.models import BaseModel
from odoo.tests import HttpCase, TransactionCase, tagged
from odoo.tests.common import DEFAULT_SUCCESS_SIGNAL, ChromeBrowser, new_test_user

PRODUCT_MODEL = "product.product"
ORDER_MODEL = "sale.order"
PHONE_AGENT = "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0 Mobile Safari/537.36"
FAKE_CAMERA = """
    window.BarcodeDetector = class ZXingBarcodeDetector {
        static async getSupportedFormats() { return ["qr_code"]; }
        setCropArea() {}
        async detect() {
            const code = window.scannedCode;
            window.scannedCode = null;
            return code ? [{ rawValue: code }] : [];
        }
    };
    navigator.mediaDevices.getUserMedia = async () => {
        const canvas = document.createElement("canvas");
        const context = canvas.getContext("2d");
        setInterval(() => context.fillRect(0, 0, canvas.width, canvas.height), 50);
        return canvas.captureStream();
    };
"""
NO_CAMERA = 'Object.defineProperty(Navigator.prototype, "mediaDevices", { get: () => undefined });'
SCAN_HELPERS = """
    async function waitFor(check, message) {
        const deadline = Date.now() + 15000;
        while (Date.now() < deadline) {
            const result = check();
            if (result) return result;
            await new Promise((resolve) => setTimeout(resolve, 25));
        }
        throw new Error(message);
    }
    const press = (element) => {
        element.dispatchEvent(new MouseEvent("mousedown", { bubbles: true }));
        element.click();
    };
    const input = () => document.querySelector(".o_command_palette input");
    const homeButton = () => document.querySelector(".o_house_record_search [aria-label='Scan barcode']");
    const paletteButton = () => document.querySelector(".o_command_palette [aria-label='Scan barcode']");
"""
HOLD_SEARCH = """
    const originalOpen = XMLHttpRequest.prototype.open;
    const originalSend = XMLHttpRequest.prototype.send;
    const held = new Map();
    XMLHttpRequest.prototype.open = function(method, url, ...args) {
        this.holdSearch = url === "/house_record_search/find";
        return originalOpen.call(this, method, url, ...args);
    };
    XMLHttpRequest.prototype.send = function(body) {
        const request = this.holdSearch && JSON.parse(body).params;
        if (request) {
            const queue = held.get(request.term) || [];
            queue.push([request.kind, () => new Promise((resolve) => {
                this.addEventListener("loadend", resolve, { once: true });
                originalSend.call(this, body);
            })]);
            held.set(request.term, queue);
            return;
        }
        return originalSend.call(this, body);
    };
    const send = async (value, kind) => {
        const requests = await waitFor(() => held.get(value)?.length && held.get(value),
            "Search never started: " + value);
        const selected = requests.filter(([key]) => !kind || key === kind);
        held.set(value, requests.filter((request) => !selected.includes(request)));
        await Promise.all(selected.map(([, release]) => release()));
    };
"""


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
        self.env["res.partner"].create({"name": "Visible Search Result", "city": "Test City"})
        self.env["res.partner"].create({"name": "Hidden Search Result", "company_id": company.id})
        search = self.env["house.record.search"].with_user(user).with_context(allowed_company_ids=[user.company_id.id])
        self.assertNotIn("orders", search._readable_kinds())
        self.assertEqual(search._find("orders", "123"), {})
        self.assertEqual(search._find("contacts", "Se"), {})
        hits = search._find("contacts", "Search Result")["hits"]
        self.assertEqual([(hit["name"], hit["detail"]) for hit in hits], [("Visible Search Result", "Test City")])

    def test_details_omit_a_parent_hidden_by_record_rules(self) -> None:
        parent = self.env["res.partner"].create({"name": "Search Guarded Parent", "is_company": True})
        contact = self.env["res.partner"].create({"name": "Search Readable Child", "parent_id": parent.id})
        user = new_test_user(self.env, login="search-detail-staff", groups="base.group_user")
        self.env["ir.access"].create(
            {
                "name": "Keep the parent out of search details",
                "model_id": self.env["ir.model"]._get_id("res.partner"),
                "operation": "r",
                "domain": repr([("id", "!=", parent.id)]),
            }
        )
        search = self.env["house.record.search"].with_user(user)
        kinds = search._search_kinds()
        kinds["contacts"] = replace(kinds["contacts"], title_fields=(("parent_id",),))
        with patch.object(type(search), "_search_kinds", return_value=kinds):
            hits = search._find("contacts", contact.name)["hits"]
        self.assertEqual(
            [(hit["id"], hit["name"], hit["detail"]) for hit in hits], [(contact.id, contact.with_user(user).display_name, "")]
        )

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
                if kind == "orders":
                    self.assertEqual([hit["detail"] for hit in hits], [other.display_name, other.display_name])
        hits = search._find("contacts", "Search Customer")["hits"]
        self.assertEqual([hit["id"] for hit in hits], [other.id, customer.id])
        self.assertTrue(hits[1]["status"])

    def test_sales_completion_uses_invoice_and_delivery_status(self) -> None:
        if ORDER_MODEL not in self.env:
            self.skipTest("Sales is installed by the focused test add-on")
        partner = self.env["res.partner"].create({"name": "Search Order Customer"})
        orders = self.env[ORDER_MODEL]
        open_order, invoiced, manual, canceled = orders.create(
            [
                {"name": f"Sales completion {index}", "partner_id": partner.id, "state": state}
                for index, state in enumerate(("sale", "sale", "sale", "cancel"))
            ]
        )
        manual.invoicing_closed = True
        invoiced.invoice_status = "invoiced"
        search = self.env["house.record.search"]
        for order, closed in ((open_order, False), (invoiced, True), (manual, True), (canceled, True)):
            (hit,) = search._find("orders", order.name)["hits"]
            self.assertEqual((hit["id"], bool(hit["status"])), (order.id, closed))
        if "delivery_status" in orders._fields:
            invoiced.delivery_status = "partial"
            self.assertFalse(search._find("orders", invoiced.name)["hits"][0]["status"])
            invoiced.delivery_status = "full"
            self.assertTrue(search._find("orders", invoiced.name)["hits"][0]["status"])

    def test_dependent_addon_can_register_a_kind_and_reorder_an_existing_kind(self) -> None:
        search = self.env["house.record.search"]
        kinds = search._search_kinds()
        kinds["contacts"] = replace(kinds["contacts"], sequence=90)
        kinds["companies"] = SearchKind("res.company", "Companies", 5)
        company = self.env["res.company"].create({"name": "Search Fixture Company"})
        with patch.object(type(search), "_search_kinds", return_value=kinds):
            self.assertEqual(search._find("contacts", "company")["sequence"], 90)
            self.assertEqual([hit["id"] for hit in search._find("companies", company.name)["hits"]], [company.id])

    def test_scope_filters_direct_and_alternate_matches(self) -> None:
        company, person = self.env["res.partner"].create(
            [
                {"name": "Outside query", "city": "Scoped-902"},
                {"name": "Scoped-902", "city": "Scoped-902"},
            ]
        )
        search = self.env["house.record.search"]
        kinds = search._search_kinds()
        scope = fields.Domain("id", "=", company.id)
        kinds["contacts"] = replace(
            kinds["contacts"],
            exact_fields=("name",),
            number_fields=(),
            extra_matches=lambda operator, query: fields.Domain("city", operator, query),
            scope=scope,
        )
        with patch.object(type(search), "_search_kinds", return_value=kinds):
            for term, exact in ((person.name, True), ("Scoped", False)):
                result = search._find("contacts", term)
                self.assertEqual([(hit["id"], hit["exact"]) for hit in result["hits"]], [(company.id, exact)])
                self.assertEqual(
                    self.env["res.partner"].search(fields.Domain(result["scope"]) & fields.Domain("id", "=", person.id)),
                    person.browse(),
                )
                listed = self.env["res.partner"].search(fields.Domain(result["list_filter"]))
                self.assertIn(company, listed)
                self.assertNotIn(self.env.user.partner_id, listed)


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
        search = self.env["house.record.search"]
        kinds = search._search_kinds()
        kinds["contacts"] = replace(
            kinds["contacts"],
            scope=fields.Domain("id", "in", (other | contact).ids),
            list_action="base.action_partner_form",
        )
        configured_kinds = patch.object(type(search), "_search_kinds", return_value=kinds)
        configured_kinds.start()
        self.addCleanup(configured_kinds.stop)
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
                const findRecord = (name) => [...document.querySelectorAll(".o_house_record_hit .o_command_name")]
                    .find((hit) => hit.textContent.trim() === name);
                const contactName = {json.dumps(contact.name)};
                const trigger = document.querySelector(".o_house_record_search input");
                const type = (input, value) => {{
                    input.value = value;
                    input.dispatchEvent(new InputEvent("input", {{ bubbles: true }}));
                }};
                const keydown = (element, key, options = {{}}) =>
                    element.dispatchEvent(new KeyboardEvent("keydown", {{ key, bubbles: true, cancelable: true, ...options }}));
                trigger.focus();
                await waitFor(() => document.activeElement.matches(palette + " input"));
                document.body.dispatchEvent(new MouseEvent("mousedown", {{ bubbles: true }}));
                await waitFor(() => !document.querySelector(palette) && document.activeElement === trigger);
                trigger.dispatchEvent(new FocusEvent("focus"));
                if (document.querySelector(palette)) throw new Error("Restored focus reopened Home search");
                const nonSearchKeys = [["a", {{ ctrlKey: true }}], ["a", {{ isComposing: true }}], ["F2", {{}}], ["#", {{}}]];
                for (const [key, options] of nonSearchKeys) {{
                    if (!keydown(trigger, key, options)) throw new Error("Home intercepted a non-search key");
                }}
                type(trigger, "555");
                type(trigger, "555-123");
                const bufferedInput = await waitFor(() => document.querySelector(palette + " input"));
                if (bufferedInput.value !== "555-123") {{
                    throw new Error("Home lost characters while opening: " + bufferedInput.value);
                }}
                const otherName = {json.dumps(other.name)};
                await waitFor(() => findRecord(otherName));
                findRecord(otherName).click();
                const opened = (name) => document.querySelector(".o_form_view [name=name] input")?.value === name;
                await waitFor(() => opened(otherName));
                await waitFor(() => !document.querySelector(palette));
                document.activeElement.dispatchEvent(new KeyboardEvent("keydown", {{
                    key: "k", code: "KeyK", ctrlKey: true, bubbles: true,
                }}));
                const input = await waitFor(() => document.querySelector(palette + " input"));
                type(input, "Searchproof");
                await waitFor(() => findRecord(otherName));
                const productName = {json.dumps(product_name)};
                if (productName) {{
                    await waitFor(() => findRecord(productName));
                    if (document.querySelector(".o_house_record_hit .o_command_name").textContent.trim() !== productName) {{
                        throw new Error("A partial record preceded the exact match");
                    }}
                }}
                const selected = () => document.querySelector(palette + " .o_command[aria-selected=true]");
                const isShowAll = (command) => Boolean(command.querySelector(".o_house_record_show_all"));
                if (isShowAll(selected())) throw new Error("Results opened with Show all selected");
                const first = selected();
                const step = async (key) => {{
                    const before = selected();
                    keydown(input, key);
                    return waitFor(() => selected() !== before && selected());
                }};
                if (!isShowAll(await step("ArrowUp"))) throw new Error("Show all is not above the first result");
                if ((await step("ArrowDown")) !== first) throw new Error("The first result is not below Show all");
                await step("ArrowUp");
                const count = document.querySelectorAll(palette + " .o_command").length;
                for (let position = 1; position < count; position++) {{
                    const above = selected().getBoundingClientRect().top;
                    if ((await step("ArrowDown")).getBoundingClientRect().top <= above) {{
                        throw new Error("The arrow keys do not follow the results down the screen");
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
                const facet = await waitFor(() => [...document.querySelectorAll(".o_searchview_facet")]
                    .find((node) => node.textContent.includes(otherName)));
                const rows = () => [...document.querySelectorAll(".o_list_view .o_data_row")];
                await waitFor(() => rows().length === 1 && rows()[0].textContent.includes(otherName));
                facet.querySelector(".o_facet_remove").click();
                await waitFor(() => !facet.isConnected && rows().length === 2 &&
                    rows().some((row) => row.textContent.includes(contactName)));
                console.log({json.dumps(DEFAULT_SUCCESS_SIGNAL)});
            }})()""",
            ready="Boolean(document.querySelector('.o_house_record_search input'))",
            login="admin",
        )

    def test_chosen_record_opens_on_the_page_its_model_asks_for(self) -> None:
        chosen, page = self.env["res.partner"].create([{"name": "Pageproof Chosen"}, {"name": "Pageproof Own Page"}])

        def open_own_page(records: BaseModel) -> dict:
            target = page if records == chosen else records
            return {"type": "ir.actions.act_window", "res_model": target._name, "res_id": target.id, "views": [(False, "form")]}

        own_page = patch.object(type(chosen), "get_record_default_action", open_own_page)
        own_page.start()
        self.addCleanup(own_page.stop)
        self.browser_js(
            "/odoo/house-home",
            f"""(async () => {{
                {SCAN_HELPERS}
                press(document.querySelector(".o_house_record_search input"));
                await waitFor(input, "The search did not open");
                input().value = {json.dumps(chosen.name)};
                input().dispatchEvent(new InputEvent("input", {{ bubbles: true }}));
                const hit = await waitFor(() => document.querySelector(".o_house_record_hit"), "The record was not found");
                hit.click();
                await waitFor(() => !input() && document.querySelector(".o_form_view [name=name] input")?.value ===
                    {json.dumps(page.name)}, "The record did not open on its own page");
                console.log({json.dumps(DEFAULT_SUCCESS_SIGNAL)});
            }})()""",
            ready="Boolean(document.querySelector('.o_house_record_search input'))",
            login="admin",
        )

    def test_early_enter_waits_for_the_exact_query(self) -> None:
        unique, duplicate, _other, replacement = self.env["res.partner"].create(
            [{"name": name} for name in ("Waitkey-10001", "Waitkey-10002", "Waitkey-10002", "Waitkey-10003")]
        )
        self.browser_js(
            "/odoo/house-home",
            f"""(async () => {{
                async function waitFor(check, message) {{
                    const deadline = Date.now() + 15000;
                    while (Date.now() < deadline) {{
                        const result = check();
                        if (result) return result;
                        await new Promise((resolve) => setTimeout(resolve, 25));
                    }}
                    throw new Error(message);
                }}
                const palette = ".o_command_palette";
                const input = () => document.querySelector(palette + " input");
                const opened = () => document.querySelector(".o_form_view [name=name] input")?.value;
                const key = (target, value) => target.dispatchEvent(
                    new KeyboardEvent("keydown", {{ key: value, bubbles: true, cancelable: true }}));
                {HOLD_SEARCH}
                const unique = {json.dumps(unique.name)};
                const duplicate = {json.dumps(duplicate.name)};
                const replacement = {json.dumps(replacement.name)};
                const trigger = document.querySelector(".o_house_record_search input");
                key(document.body, unique[0]);
                trigger.value = unique;
                trigger.dispatchEvent(new InputEvent("input", {{ bubbles: true }}));
                key(trigger, "Enter");
                await send(unique, "contacts");
                await waitFor(
                    () => document.querySelector(palette + " .o_house_record_hit")?.textContent.includes(unique),
                    "The first provider did not return the exact match"
                );
                await send(unique);
                await waitFor(() => opened() === unique, "Early Enter did not open the unique exact match");

                document.activeElement.dispatchEvent(new KeyboardEvent("keydown", {{
                    key: "k", code: "KeyK", ctrlKey: true, bubbles: true,
                }}));
                await waitFor(input, "Shortcut did not open the palette");
                const type = (value) => {{
                    input().value = value;
                    input().dispatchEvent(new InputEvent("input", {{ bubbles: true }}));
                }};
                type(duplicate);
                key(input(), "Enter");
                await send(duplicate);
                const hits = () => [...document.querySelectorAll(palette + " .o_house_record_hit")];
                await waitFor(() => hits().filter((hit) => hit.textContent.includes(duplicate)).length === 2,
                    "The two exact results were not left open");

                type(unique);
                await waitFor(() => held.get(unique)?.length, "First lookup was not delayed");
                key(input(), "Enter");
                type(replacement);
                await send(replacement);
                await send(unique);
                if (!hits().some((hit) => hit.textContent.includes(replacement))) {{
                    throw new Error("A queued Enter opened a result after the text changed");
                }}
                type(unique);
                key(input(), "Enter");
                await send(unique);
                await waitFor(() => !input() && opened() === unique, "Early Enter in the open palette did not open the match");
                console.log({json.dumps(DEFAULT_SUCCESS_SIGNAL)});
            }})()""",
            ready="Boolean(document.querySelector('.o_house_record_search input'))",
            login="admin",
        )


@tagged("-at_install", "post_install")
class TestRecordSearchTouch(HttpCase):
    touch_enabled = True

    def test_tap_keeps_a_text_input_focused_and_closing_leaves_it_unfocused(self) -> None:
        wait_for_code = ChromeBrowser._wait_code_ok

        def tap_search_then_wait(browser: ChromeBrowser, *args: Any, **kwargs: Any) -> None:
            center = browser._websocket_request(
                "Runtime.evaluate",
                params={
                    "expression": """(({ x, y, width, height }) => ({ x: x + width / 2, y: y + height / 2 }))(
                        document.querySelector(".o_house_record_search :is(button, input)").getBoundingClientRect())""",
                    "returnByValue": True,
                },
            )["result"]["value"]
            browser._websocket_request("Emulation.setTouchEmulationEnabled", params={"enabled": True})
            for event, points in (("touchStart", [center]), ("touchEnd", [])):
                browser._websocket_request("Input.dispatchTouchEvent", params={"type": event, "touchPoints": points})
            wait_for_code(browser, *args, **kwargs)

        with patch.object(ChromeBrowser, "_wait_code_ok", tap_search_then_wait):
            self.browser_js(
                "/odoo/house-home",
                """(async () => {
                    const deadline = Date.now() + 15000;
                    while (!document.activeElement.matches(".o_command_palette input")) {
                        if (Date.now() > deadline) throw new Error("The search never took the focus");
                        await new Promise((resolve) => setTimeout(resolve, 25));
                    }
                    await new Promise((resolve) => setTimeout(resolve, 500));
                    const { focused, afterClick } = window.tapRecord;
                    if (afterClick !== "INPUT") throw new Error("The tap ended without a text input focused");
                    if (focused.slice(focused.indexOf("INPUT")).some((tag) => tag !== "INPUT")) {
                        throw new Error("Focus left the text inputs: " + focused.join(" > "));
                    }
                    if (document.activeElement.value !== "Sa") throw new Error("Early text was lost");
                    document.body.dispatchEvent(new MouseEvent("mousedown", { bubbles: true }));
                    await new Promise((resolve) => setTimeout(resolve, 500));
                    if (document.querySelector(".o_command_palette")) throw new Error("The search did not stay closed");
                    if (document.activeElement.closest(".o_house_record_search")) {
                        throw new Error("Closing put the focus back in the box");
                    }
                    console.log("""
                + json.dumps(DEFAULT_SUCCESS_SIGNAL)
                + """);
                })()""",
                ready="""(() => {
                    if (!document.querySelector(".o_house_record_search :is(button, input)")) return false;
                    if (!window.tapRecord) {
                        window.tapRecord = { focused: [] };
                        document.addEventListener("focusin", (event) => tapRecord.focused.push(event.target.tagName), true);
                        window.addEventListener("click", () => {
                            tapRecord.afterClick = document.activeElement.tagName;
                            document.activeElement.value = "Sa";
                        }, { once: true });
                    }
                    return true;
                })()""",
                login="admin",
            )


@tagged("-at_install", "post_install")
class TestRecordSearchScan(HttpCase):
    browser_size = "360x780"

    def _run_on_phone(self, camera: str, code: str) -> None:
        navigate = ChromeBrowser.navigate_to

        def navigate_as_phone(browser: ChromeBrowser, *args: Any, **kwargs: Any) -> None:
            browser._websocket_request("Emulation.setUserAgentOverride", params={"userAgent": PHONE_AGENT})
            browser._websocket_request("Page.addScriptToEvaluateOnNewDocument", params={"source": camera})
            navigate(browser, *args, **kwargs)

        with patch.object(ChromeBrowser, "navigate_to", navigate_as_phone):
            self.browser_js(
                "/odoo/house-home",
                f"(async () => {{ {SCAN_HELPERS} {code} console.log({json.dumps(DEFAULT_SUCCESS_SIGNAL)}); }})()",
                ready="Boolean(document.querySelector('.o_house_record_search input'))",
                login="admin",
            )

    def test_scan_from_the_home_button_opens_the_only_exact_match(self) -> None:
        contact = self.env["res.partner"].create({"name": "Scanproof-7001"})
        self._run_on_phone(
            FAKE_CAMERA,
            f"""
            const code = {json.dumps(contact.name)};
            press(homeButton());
            await waitFor(() => document.querySelector(".o-barcode-modal video"), "The camera did not open");
            if (input() || document.activeElement.tagName === "INPUT") {{
                throw new Error("The home button opened the search or focused the box first");
            }}
            window.scannedCode = "  " + code + "  ";
            await waitFor(() => !input() && document.querySelector(".o_form_view [name=name] input")?.value === code,
                "The scan did not open its only exact match");
            """,
        )

    def test_scan_waits_for_every_kind_and_typing_cancels_it(self) -> None:
        names = ("Scanproof-7002", "Scanproof-7002", "Scanproof-7003 Extra", "Scanproof-7004")
        contact, twin, _partial, unique = self.env["res.partner"].create([{"name": name} for name in names])
        search = self.env["house.record.search"]
        kinds = search._search_kinds()
        kinds["contacts"] = replace(kinds["contacts"], scope=fields.Domain("id", "!=", twin.id))
        kinds["twins"] = SearchKind("res.partner", "Twins", 90, scope=fields.Domain("id", "=", twin.id))
        with patch.object(type(search), "_search_kinds", return_value=kinds):
            self._run_on_phone(
                FAKE_CAMERA,
                f"""
                {HOLD_SEARCH}
                const duplicate = {json.dumps(contact.name)};
                const partial = "Scanproof-7003";
                const unique = {json.dumps(unique.name)};
                const camera = () => document.querySelector(".o-barcode-modal video");
                const hits = () => document.querySelectorAll(".o_house_record_hit").length;
                const type = (value) => {{
                    input().value = value;
                    input().dispatchEvent(new InputEvent("input", {{ bubbles: true }}));
                }};
                const scan = async (value) => {{
                    press(paletteButton());
                    await waitFor(camera, "The search button did not open the camera");
                    window.scannedCode = value;
                    await waitFor(() => !camera() && input()?.value === value, "Scan did not fill " + value);
                }};
                const staysListed = async (count, message) => {{
                    await waitFor(() => hits() === count, message + ": results are missing");
                    await new Promise((resolve) => setTimeout(resolve, 500));
                    if (!input() || document.querySelector(".o_form_view")) throw new Error(message);
                }};

                press(document.querySelector(".o_house_record_search input"));
                await waitFor(input, "The search did not open");
                type(unique);
                await send(unique);
                await staysListed(1, "Typing a code opened a record");

                await scan(duplicate);
                await send(duplicate, "contacts");
                await staysListed(1, "A scan opened before every kind answered");
                await send(duplicate);
                await staysListed(2, "Two exact matches opened a record");

                press(paletteButton());
                await waitFor(camera, "The search button did not open the camera");
                press(document.querySelector(".o-barcode-modal [aria-label=Close]"));
                await waitFor(() => !camera(), "The camera did not close");

                await scan(partial);
                await send(partial);
                await staysListed(1, "A partial match opened a record");

                await scan(unique);
                await waitFor(() => held.get(unique)?.length, "The scan lookup was not delayed");
                type(unique);
                await new Promise((resolve) => setTimeout(resolve, 500));
                await send(unique);
                await staysListed(1, "A scan opened a record after the person typed");

                await scan(unique);
                await send(unique);
                await waitFor(() => !input() && document.querySelector(".o_form_view [name=name] input")?.value === unique,
                    "The scan did not open its only exact match");
                """,
            )

    def test_menu_only_search_offers_no_scan(self) -> None:
        self._run_on_phone(
            FAKE_CAMERA,
            """
            press(document.querySelector(".o_house_record_search input"));
            await waitFor(paletteButton, "The search offers no scan");
            input().value = "/";
            input().dispatchEvent(new InputEvent("input", { bubbles: true }));
            await waitFor(() => !paletteButton(), "The menu-only search still offers a scan");
            """,
        )

    def test_no_camera_means_no_scan_button(self) -> None:
        self._run_on_phone(
            NO_CAMERA,
            """
            if (homeButton()) throw new Error("The home box offers a scan without a camera");
            press(document.querySelector(".o_house_record_search input"));
            await waitFor(input, "The search did not open");
            if (paletteButton()) throw new Error("The search offers a scan without a camera");
            """,
        )
