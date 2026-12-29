import { Component } from "@odoo/owl";
import { AppGrid } from "@house_standard/app_grid/app_grid";
import { patch } from "@web/core/utils/patch";
import { useService } from "@web/core/utils/hooks";

export class RecordSearchBox extends Component {
    static template = "house_record_search.RecordSearchBox";

    setup() {
        this.commandService = useService("command");
    }

    openRecordSearch(event) {
        const input = event.currentTarget.elements.namedItem("recordSearch");
        this.commandService.openMainPalette({ searchValue: input.value.trim() });
        input.value = "";
    }
}

patch(AppGrid, { components: { ...AppGrid.components, RecordSearchBox } });
