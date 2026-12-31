import { defineMailModels } from "@mail/../tests/mail_test_helpers";
import { describe, expect, test } from "@odoo/hoot";
import { Component, xml } from "@odoo/owl";
import { contains, mountWithCleanup, patchWithCleanup } from "@web/../tests/web_test_helpers";
import { session } from "@web/session";
import { PracticeScanner } from "@direct_scanner/practice_scanner";

class PracticeFixture extends Component {
    static components = { PracticeScanner };
    static template = xml`
        <div>
            <input class="practice-target" type="text"/>
            <PracticeScanner/>
        </div>
    `;
}

defineMailModels();

describe("Practice scanner", () => {
    test("the panel stays absent without labels from the session", async () => {
        patchWithCleanup(session, { direct_scanner_practice_labels: undefined });
        await mountWithCleanup(PracticeFixture);
        expect(".o_direct_scanner_practice").toHaveCount(0);
    });

    test("the panel keeps the scan target and sends the keys followed by Enter", async () => {
        patchWithCleanup(session, {
            direct_scanner_practice_labels: [
                { group: "Sample job", name: "Sample label", code: "DEMO-123" },
            ],
        });
        await mountWithCleanup(PracticeFixture);
        await contains(".o_direct_scanner_open_practice").click();
        expect(".o_direct_scanner_practice h2").toHaveText("Sample job");
        const field = document.querySelector(".practice-target");
        await contains(field).click();
        const keys = [];
        field.addEventListener("keydown", (event) => keys.push(event.key));
        await contains(".o_direct_scanner_practice_label").click();
        expect(keys).toEqual([..."DEMO-123", "Enter"]);
        expect(document.activeElement === field).toBe(true);
        expect(field).toHaveValue("DEMO-123");
        const panel = document.querySelector(".o_direct_scanner_practice section").getBoundingClientRect();
        expect(panel.left >= 0 && panel.right <= window.innerWidth).toBe(true);
        await contains(".o_direct_scanner_practice .btn-close").click();
        expect(".o_direct_scanner_practice section").toHaveCount(0);
        expect(document.activeElement === field).toBe(true);
    });
});
