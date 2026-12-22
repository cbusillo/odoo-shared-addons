import { animationFrame, expect, press, queryOne, test } from "@odoo/hoot";
import { download } from "@web/core/network/download";
import { patch } from "@web/core/utils/patch";
import { routeReport } from "@printnode_direct_print/printing";
import {
    contains,
    defineActions,
    defineModels,
    getService,
    mountWithCleanup,
    models,
    mountView,
    onRpc,
} from "@web/../tests/web_test_helpers";
import { WebClient } from "@web/webclient/webclient";

test("ordinary reports keep the native download path", async () => {
    expect(await routeReport({ report_type: "qweb-pdf" }, {})).toBe(false);
});

test("direct reports preserve wizard data and selected records without choosing a printer", async () => {
    const action = {
        id: 42,
        report_type: "qweb-pdf",
        printnode_direct: true,
        data: { form: { quantity: 2 } },
        context: { active_ids: [17], allowed_company_ids: [1] },
        close_on_report_download: true,
    };
    const orm = {
        async call(model, method, args, kwargs) {
            expect(model).toBe("ir.actions.report");
            expect(method).toBe("printnode_print");
            expect(args).toEqual([[action.id]]);
            expect(kwargs.res_ids).toBe(null);
            expect(kwargs.data).toEqual(action.data);
            expect.step("prepared");
            return { state: "prepared", printer: "Receiving" };
        },
    };
    expect(await routeReport(action, orm)).toBe(true);
    expect.verifySteps(["prepared"]);
});

test("printing failures propagate without success or download fallback", async () => {
    const orm = {
        call: async () => {
            throw new Error("fixture offline");
        },
    };
    await expect(
        routeReport({ id: 42, report_type: "qweb-pdf", printnode_direct: true }, orm)
    ).rejects.toThrow();
});

test("the native action path prints and preserves close callbacks", async () => {
    onRpc("printnode_print", ({ kwargs }) => {
        expect(kwargs.res_ids).toBe(null);
        expect(kwargs.data).toEqual({ form: { quantity: 2 } });
        expect.step("prepared");
        return { state: "prepared", printer: "Receiving" };
    });
    await mountWithCleanup(WebClient);
    const action = {
        id: 42,
        type: "ir.actions.report",
        name: "Fixture report",
        report_name: "fixture",
        report_type: "qweb-pdf",
        printnode_direct: true,
        context: { active_ids: [17] },
        data: { form: { quantity: 2 } },
    };
    for (const close of [false, true]) {
        await getService("action").doAction(
            { ...action, close_on_report_download: close },
            { onClose: () => expect.step("closed") }
        );
    }
    expect.verifySteps(["prepared", "closed", "prepared", "closed"]);
});

class PrintMenuRecord extends models.Model {
    _records = [{ id: 1 }, { id: 2 }];
}

defineModels([PrintMenuRecord]);
defineActions([
    {
        id: 42,
        type: "ir.actions.report",
        name: "Direct report",
        report_name: "direct_fixture",
        report_type: "qweb-pdf",
        printnode_direct: true,
    },
]);

for (const menu of ["form", "single report", "list"]) {
    test.tags("desktop");
    test(`the ${menu} Print menu can download or print the same records`, async () => {
        const isList = menu === "list";
        const activeIds = isList ? [1, 2] : [1];
        onRpc("has_group", () => true);
        const reports = [{ id: 42, name: "Direct report", printnode_direct: true }];
        if (menu !== "single report") {
            reports.push({ id: 43, name: "Ordinary report", printnode_direct: false });
        }
        onRpc("printnode_print", ({ kwargs }) => {
            expect(kwargs.res_ids).toEqual(activeIds);
            expect.step("print");
            return { state: "prepared" };
        });
        onRpc("/report/get_pdf_engine_state", () => "ok");
        patch(download, {
            async _download({ data }) {
                const [reportUrl] = JSON.parse(data.data);
                expect(reportUrl.split("/").at(-1)).toBe(activeIds.join(","));
                expect.step("download");
            },
        });

        const type = isList ? "list" : "form";
        await mountView({
            type,
            resModel: "print.menu.record",
            resId: 1,
            arch: `<${type}><field name="display_name"/></${type}>`,
            actionMenus: { print: reports },
            loadActionMenus: true,
        });
        if (isList) {
            await contains("thead .o_list_record_selector input").click();
        }

        async function openPrintMenu() {
            await contains(
                isList
                    ? ".o_cp_action_menus button:contains(Print)"
                    : ".o_cp_action_menus i[data-icon='more_vert']"
            ).click();
            if (menu === "form") {
                await contains("button.o-dropdown:contains(Print)").click();
            }
        }

        await openPrintMenu();
        const downloadButton = "button.o_printnode_download_pdf[aria-label][data-tooltip]";
        expect(downloadButton).toHaveCount(1);
        const accessibleName = queryOne(downloadButton).getAttribute("aria-label");
        expect(accessibleName.includes(reports[0].name)).toBe(true);
        if (menu !== "single report") {
            expect(".o-dropdown-item:contains(Ordinary report)").toHaveCount(1);
        }
        if (isList) {
            const printItem = /** @type {HTMLElement} */ (
                queryOne(".o-dropdown-item:contains(Direct report)")
            );
            printItem.focus();
            await press("ArrowDown");
            expect(downloadButton).toBeFocused();
            await press("Enter");
        } else {
            await contains(downloadButton).click();
        }
        await expect.waitForSteps(["download"]);
        await animationFrame();
        if (isList) {
            await contains("thead .o_list_record_selector input").check();
        }
        expect(".o-dropdown--menu").toHaveCount(0);
        await openPrintMenu();
        await contains(".o-dropdown-item:contains(Direct report)").click();
        await expect.waitForSteps(["print"]);
        await animationFrame();
        expect(".o-dropdown--menu").toHaveCount(0);
    });
}
