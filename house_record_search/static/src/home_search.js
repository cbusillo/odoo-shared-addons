import { Component, signal, useListener } from "@odoo/owl";
import { AppGrid } from "@house_standard/app_grid/app_grid";
import { patch } from "@web/core/utils/patch";
import { useService } from "@web/core/utils/hooks";
import { searchPlaceholder } from "./record_search";

export class RecordSearchBox extends Component {
    static template = "house_record_search.RecordSearchBox";
    placeholder = searchPlaceholder;
    trigger = signal.ref();

    setup() {
        this.commandService = useService("command");
        useListener(document, "keydown", (event) => this.startTyping(event));
    }

    startTyping(event) {
        if (
            (event.target !== document.body && event.target !== this.trigger()) ||
            event.target !== document.activeElement ||
            event.defaultPrevented ||
            event.isComposing ||
            event.repeat ||
            event.ctrlKey ||
            event.metaKey ||
            event.altKey ||
            !/^[\p{L}\p{N}]$/u.test(event.key)
        ) {
            return;
        }
        if (this.homeSearch && this.homeSearch.pending !== null) {
            this.homeSearch.pending += event.key;
            event.preventDefault();
        } else if (this.openRecordSearch(event.key)) {
            event.preventDefault();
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

    openRecordSearch(searchValue = "") {
        if (this.homeSearch || document.body.classList.contains("modal-open")) {
            return false;
        }
        const homeSearch = { pending: searchValue };
        this.homeSearch = homeSearch;
        this.commandService.openMainPalette({ searchValue, houseHomeSearch: homeSearch }, () => {
            this.restoringFocus = true;
            requestAnimationFrame(() => {
                this.trigger()?.focus({ preventScroll: true });
                this.homeSearch = null;
            });
        });
        return true;
    }
}

patch(AppGrid, { components: { ...AppGrid.components, RecordSearchBox } });
