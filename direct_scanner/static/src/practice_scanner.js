import { Component, signal } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { session } from "@web/session";

function insertKey(key) {
    const field = document.activeElement;
    if (
        !(field instanceof HTMLInputElement || field instanceof HTMLTextAreaElement) ||
        field.readOnly || field.disabled || field.selectionStart === null
    ) {
        return;
    }
    const input = { data: key, inputType: "insertText", bubbles: true };
    if (field.dispatchEvent(new InputEvent("beforeinput", { ...input, cancelable: true }))) {
        field.setRangeText(key, field.selectionStart, field.selectionEnd, "end");
        field.dispatchEvent(new InputEvent("input", input));
    }
}

function sendCode(code) {
    for (const key of [...code, "Enter"]) {
        const target = document.activeElement || document.body;
        const options = { key, bubbles: true, cancelable: true, composed: true };
        if (target.dispatchEvent(new KeyboardEvent("keydown", options)) && key !== "Enter") {
            insertKey(key);
        }
        (document.activeElement || target).dispatchEvent(new KeyboardEvent("keyup", options));
    }
}

export class PracticeScanner extends Component {
    static template = "direct_scanner.PracticeScanner";
    open = signal(false);
    sendCode = sendCode;

    get labels() {
        return session.direct_scanner_practice_labels || [];
    }

    get groups() {
        const groups = new Map();
        for (const label of this.labels) {
            const name = label.group || "";
            if (!groups.has(name)) {
                groups.set(name, []);
            }
            groups.get(name).push(label);
        }
        return [...groups];
    }
}

registry.category("main_components").add("direct_scanner.practice", { Component: PracticeScanner });
