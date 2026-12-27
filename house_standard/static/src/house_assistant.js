import { rpc } from "@web/core/network/rpc";
import { registry } from "@web/core/registry";
import { session } from "@web/session";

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
        async function ring() {
            if (!(await isListening(origin))) {
                await rpc("/house_standard/assistant/unavailable");
            }
        }
        busService.subscribe("house_standard/assistant_waiting", ring);
        rpc("/house_standard/assistant/waiting").then((waiting) => {
            if (waiting) {
                return ring();
            }
        });
    },
});
