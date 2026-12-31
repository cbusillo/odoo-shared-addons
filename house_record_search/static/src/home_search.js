import { Component, signal, useListener } from "@odoo/owl";
import { AppGrid } from "@house_standard/app_grid/app_grid";
import { Dialog } from "@web/core/dialog/dialog";
import { patch } from "@web/core/utils/patch";
import { useService } from "@web/core/utils/hooks";
import { isRecordQuery, searchPlaceholder } from "./record_search";

export class RecordSearchBox extends Component {
    static template = "house_record_search.RecordSearchBox";
    placeholder = searchPlaceholder;
    trigger = signal.ref();

    setup() {
        this.commandService = useService("command");
        useListener(document, "keydown", (event) => this.startTyping(event));
        useListener(document, "mousedown", () => {
            if (this.homeSearch) {
                this.homeSearch.enter = null;
            }
        });
    }

    startTyping(event) {
        if (
            event.target !== document.body ||
            event.defaultPrevented ||
            event.repeat ||
            event.isComposing ||
            event.metaKey ||
            event.ctrlKey ||
            event.altKey ||
            !/^[\p{L}\p{N}]$/u.test(event.key) ||
            this.homeSearch ||
            document.body.classList.contains("modal-open")
        ) {
            return;
        }
        event.preventDefault();
        this.trigger().value = event.key;
        this.trigger().focus();
        this.openRecordSearch();
    }

    onKeydown(event) {
        if (
            event.key !== "Enter" ||
            event.isComposing ||
            event.shiftKey ||
            event.altKey ||
            event.metaKey ||
            event.ctrlKey
        ) {
            return;
        }
        if (!this.homeSearch) {
            event.preventDefault();
            this.openRecordSearch();
        } else if (this.homeSearch.queueEnter) {
            this.homeSearch.queueEnter(event);
        } else if (isRecordQuery(this.trigger().value)) {
            this.homeSearch.enter = this.trigger().value;
            event.preventDefault();
            event.stopPropagation();
        }
    }

    openOnFocus() {
        if (!this.restoringFocus) {
            this.openRecordSearch();
        }
    }

    onTriggerBlur(event) {
        if (event.relatedTarget && !document.body.classList.contains("modal-open")) {
            this.restoringFocus = false;
        }
    }

    openRecordSearch() {
        if (this.homeSearch || document.body.classList.contains("modal-open")) {
            return;
        }
        const input = this.trigger();
        const touch = window.matchMedia("(pointer: coarse)").matches;
        const homeSearch = { input, source: input, touch };
        this.homeSearch = homeSearch;
        this.commandService.openMainPalette({ searchValue: input.value, houseHomeSearch: homeSearch }, () => {
            input.value = "";
            this.restoringFocus = !touch;
            requestAnimationFrame(() => {
                if (!touch) {
                    this.trigger()?.focus({ preventScroll: true });
                }
                this.homeSearch = null;
            });
        });
    }
}

patch(Dialog.prototype, {
    setup() {
        super.setup();
        if (document.activeElement?.closest(".o_house_record_search")) {
            this.bodyTabIndex = undefined;
        }
    },
});

patch(AppGrid, { components: { ...AppGrid.components, RecordSearchBox } });
