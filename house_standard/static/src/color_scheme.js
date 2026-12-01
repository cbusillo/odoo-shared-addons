import { location } from "@web/core/browser/browser";
import { cookie } from "@web/core/browser/cookie";
import { registry } from "@web/core/registry";
import { user } from "@web/core/user";
import { useBus } from "@web/core/utils/hooks";
import { patch } from "@web/core/utils/patch";
import { useEnv } from "@web/owl2/utils";
import { FormRenderer } from "@web/views/form/form_renderer";
import { useStatusIndicator } from "@web/views/form/form_status_indicator/form_status_indicator";
import { ListController } from "@web/views/list/list_controller";

const COLLECT_RELOAD_GUARDS = "HOUSE_STANDARD:COLLECT_RELOAD_GUARDS";

function useReloadGuard(isDirty, checkPendingEdits) {
    useBus(useEnv().bus, COLLECT_RELOAD_GUARDS, ({ detail: guards }) => {
        guards.push({ isDirty, checkPendingEdits });
    });
}

patch(FormRenderer.prototype, {
    setup() {
        super.setup(...arguments);
        const { model } = this.props.record;
        const status = useStatusIndicator(model);
        useReloadGuard(
            () => status.props().isDirty || this.props.record.dirty,
            () => this.props.record.isDirty(),
        );
    },
});

patch(ListController.prototype, {
    setup() {
        super.setup(...arguments);
        useReloadGuard(() => Boolean(this.model.root.editedRecord));
    },
});

registry.category("services").add("house_device_color_scheme", {
    dependencies: ["color_scheme"],
    start({ bus }) {
        if (!user.settings.dark_mode_device_dependent) {
            return;
        }
        function getGuards() {
            const guards = [];
            bus.trigger(COLLECT_RELOAD_GUARDS, guards);
            return guards;
        }
        function hasUnsavedEdits(guards) {
            return guards.some(({ isDirty }) => isDirty());
        }

        const scheme = window.matchMedia("(prefers-color-scheme: dark)");
        let latestChange = 0;
        scheme.addEventListener("change", async ({ matches }) => {
            const change = ++latestChange;
            cookie.set("color_scheme", matches ? "dark" : "light");
            const guards = getGuards();
            if (hasUnsavedEdits(guards)) {
                return;
            }
            const pendingEdits = await Promise.all(
                guards.map(({ checkPendingEdits }) => checkPendingEdits?.()),
            );
            if (
                change === latestChange &&
                !pendingEdits.some(Boolean) &&
                !hasUnsavedEdits(getGuards())
            ) {
                location.reload();
            }
        });
    },
});
