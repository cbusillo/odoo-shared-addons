import { browser } from "@web/core/browser/browser";
import { rpc } from "@web/core/network/rpc";
import { registry } from "@web/core/registry";
import { session } from "@web/session";

const TYPING_REFRESH_MS = 45000;

async function isListening(origin) {
    try {
        const response = await fetch(`${origin}/house-assistant`, {
            method: "POST",
            credentials: "omit",
            redirect: "error",
            signal: AbortSignal.timeout(3000),
        });
        if (response.ok) {
            const result = await response.json();
            return result?.version === 1 && result.listening === true;
        }
    } catch {
        return false;
    }
    return false;
}

registry.category("services").add("house_assistant", {
    dependencies: ["bus_service"],
    start(env, { bus_service: busService }) {
        const origin = session.house_assistant_origin;
        if (!origin) {
            return;
        }
        /** The chat works without a ring, so a failed check never shows the person an error. */
        const ask = (route) => rpc(route, {}, { silent: true }).catch(() => undefined);
        let nextRing;
        function ringLater() {
            browser.clearTimeout(nextRing);
            nextRing = browser.setTimeout(ringIfDue, TYPING_REFRESH_MS);
        }
        async function ring() {
            if (!(await isListening(origin))) {
                await ask("/house_standard/assistant/unavailable");
            } else if ((await ask("/house_standard/assistant/typing")) !== false) {
                ringLater();
            }
        }
        async function ringIfDue() {
            const due = await ask("/house_standard/assistant/waiting");
            if (due) {
                await ring();
            } else if (due === undefined) {
                ringLater();
            }
        }
        busService.subscribe("house_standard/assistant_waiting", ring);
        ringIfDue();
    },
});
