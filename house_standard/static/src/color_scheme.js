import { cookie } from "@web/core/browser/cookie";
import { registry } from "@web/core/registry";
import { user } from "@web/core/user";

registry.category("services").add("house_device_color_scheme", {
    dependencies: ["color_scheme"],
    start() {
        if (!user.settings.dark_mode_device_dependent) {
            return;
        }
        window
            .matchMedia("(prefers-color-scheme: dark)")
            .addEventListener("change", ({ matches }) => {
                cookie.set("color_scheme", matches ? "dark" : "light");
                window.location.reload();
            });
    },
});
