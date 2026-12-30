import { Component, signal, useListener } from "@odoo/owl";
import { AppGrid } from "@house_standard/app_grid/app_grid";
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
        const buffering = this.homeSearch?.pending != null;
        if (
            (event.target !== document.body && event.target !== this.trigger()) ||
            (event.defaultPrevented && !(buffering && event.key === "Enter")) ||
            event.isComposing ||
            event.metaKey ||
            ((event.ctrlKey || event.altKey) && !(buffering && event.getModifierState("AltGraph")))
        ) {
            return;
        }
        if (event.key === "Enter" && this.homeSearch && !event.shiftKey && !event.getModifierState("AltGraph")) {
            if (this.homeSearch.queueEnter) {
                this.homeSearch.queueEnter(event);
            } else if (isRecordQuery(this.homeSearch.pending)) {
                this.homeSearch.enter = this.homeSearch.pending;
                event.preventDefault();
                event.stopPropagation();
            }
            return;
        }
        if (this.homeSearch) {
            this.homeSearch.enter = null;
        }
        if (event.target !== document.activeElement) {
            return;
        }
        if (buffering) {
            if (event.key === "Backspace") {
                this.homeSearch.pending = [...this.homeSearch.pending].slice(0, -1).join("");
            } else if (/^[\p{L}\p{M}\p{N}\p{P}\p{S}\p{Zs}]$/u.test(event.key)) {
                this.homeSearch.pending += event.key;
            } else {
                return;
            }
            event.preventDefault();
        } else if (!event.repeat && /^[\p{L}\p{N}]$/u.test(event.key) && this.openRecordSearch(event.key)) {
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
