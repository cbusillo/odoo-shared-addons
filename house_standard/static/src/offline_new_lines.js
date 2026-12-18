import { _t } from "@web/core/l10n/translation";
import { patch } from "@web/core/utils/patch";
import { Record } from "@web/model/relational_model/record";

/**
 * Odoo 20 queues a save that loses its connection, then commits the open form as if it had saved. On a new
 * record that commit drops the create commands of its unsaved lines while the lines stay on screen, so every
 * later change, save or delete sends lines the server can't find. A new record with lines stays unsaved on
 * screen instead, and saves normally once Odoo is back.
 */
patch(Record.prototype, {
    _offlineSave() {
        if (this.isNew && this._hasLines()) {
            this.model.notification.add(
                _t("Odoo lost its connection, so this wasn't saved. Keep this page open and save again when Odoo is back."),
                { type: "warning" }
            );
            return false;
        }
        return super._offlineSave(...arguments);
    },

    _hasLines() {
        return Object.keys(this.activeFields).some(
            (name) => ["one2many", "many2many"].includes(this.fields[name].type) && this.data[name]?.records.length
        );
    },
});
