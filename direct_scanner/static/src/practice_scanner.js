import { Component, signal, useListener } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { session } from "@web/session";
import { practiceKeyEvents } from "./keyboard_scans";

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
        const keydown = new KeyboardEvent("keydown", options);
        practiceKeyEvents.add(keydown);
        if (target.dispatchEvent(keydown) && key !== "Enter") {
            insertKey(key);
        }
        (document.activeElement || target).dispatchEvent(new KeyboardEvent("keyup", options));
    }
}

export class PracticeScanner extends Component {
    static template = "direct_scanner.PracticeScanner";
    open = signal(false);
    bottomInset = signal(0);
    sendCode = sendCode;

    setup() {
        const viewport = window.visualViewport;
        if (viewport && this.labels.length) {
            const update = () => {
                this.bottomInset.set(Math.max(0, window.innerHeight - viewport.height - viewport.offsetTop));
            };
            useListener(viewport, "resize", update);
            useListener(viewport, "scroll", update);
            update();
        }
    }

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
