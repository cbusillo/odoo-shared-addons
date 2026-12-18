import { Component } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { session } from "@web/session";

class EnvironmentBanner extends Component {
    static template = "environment_banner.EnvironmentBanner";
}

const environment = session.environment_banner;
if (environment) {
    registry.category("main_components").add("environment_banner", { Component: EnvironmentBanner });
    registry.category("services").add("environment_banner", {
        dependencies: ["title"],
        start(env, { title }) {
            document.documentElement.classList.add(
                environment.testing ? "o_environment_testing" : "o_environment_nonproduction"
            );
            title.setParts({ environment: environment.label, action: title.current });
        },
    });
}
