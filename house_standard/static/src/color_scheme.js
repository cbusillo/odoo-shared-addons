import { location } from "@web/core/browser/browser";
import { cookie } from "@web/core/browser/cookie";
import { registry } from "@web/core/registry";
import { user } from "@web/core/user";
import { useBus } from "@web/core/utils/hooks";
import { patch } from "@web/core/utils/patch";
import { useEnv } from "@web/owl2/utils";
import { FormController } from "@web/views/form/form_controller";
import { ListController } from "@web/views/list/list_controller";

const CHECK_UNSAVED_EDITS = "HOUSE_STANDARD:CHECK_UNSAVED_EDITS";

function protectUnsavedEdits(hasUnsavedEdits) {
    useBus(useEnv().bus, CHECK_UNSAVED_EDITS, ({ detail }) => {
        if (hasUnsavedEdits()) {
            detail.keepPage = true;
        }
    });
}

patch(FormController.prototype, {
    setup() {
        super.setup(...arguments);
        protectUnsavedEdits(() => {
            const { isDirty, isNew } = this.statusIndicator.props();
            return isDirty || isNew;
        });
    },
});

patch(ListController.prototype, {
    setup() {
        super.setup(...arguments);
        protectUnsavedEdits(() => Boolean(this.model.root.editedRecord));
    },
});

registry.category("services").add("house_device_color_scheme", {
    dependencies: ["color_scheme"],
    start({ bus }) {
        if (!user.settings.dark_mode_device_dependent) {
            return;
        }
        window
            .matchMedia("(prefers-color-scheme: dark)")
            .addEventListener("change", ({ matches }) => {
                cookie.set("color_scheme", matches ? "dark" : "light");
                const change = { keepPage: false };
                bus.trigger(CHECK_UNSAVED_EDITS, change);
                if (!change.keepPage) {
                    location.reload();
                }
            });
    },
});
