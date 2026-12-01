import { onWillDestroy } from "@odoo/owl";
import { getHtmlFieldMetadata, htmlField } from "@html_editor/fields/html_field";
import { todoFormView } from "@project_todo/views/todo_form/todo_form_view";
import { browser } from "@web/core/browser/browser";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useBus, useService } from "@web/core/utils/hooks";

const AUTOSAVE_INTERVAL = 650;
const DESCRIPTION_CHANGED = "TODO_DESCRIPTION_CHANGED";
const DESCRIPTION_UPDATED = "todo_description_updated";

class TodoDescriptionField extends htmlField.component {
    onChange() {
        super.onChange();
        this.props.record.model.bus.trigger(DESCRIPTION_CHANGED, this);
    }
}

class TodoRecord extends todoFormView.Model.Record {
    get isSavedPersonalTodo() {
        return this.resId && !this.data.project_id;
    }

    get descriptionRevision() {
        return this._values.html_field_history_metadata?.description?.[0]?.revision_id ?? 0;
    }

    get hasDescriptionChange() {
        return "description" in this._changes;
    }

    async _save(options) {
        if (!this.isSavedPersonalTodo || !this.hasDescriptionChange) {
            return super._save(options);
        }
        const context = this.context;
        context.todo_description_revision = this.descriptionRevision;
        context.todo_description_commit =
            getHtmlFieldMetadata(this._values.description || "")["data-last-history-commits"] ||
            false;
        try {
            return await super._save(options);
        } finally {
            delete context.todo_description_revision;
            delete context.todo_description_commit;
        }
    }
}

class TodoModel extends todoFormView.Model {
    static Record = TodoRecord;
}

class TodoAutosaveController extends todoFormView.Controller {
    setup() {
        super.setup();
        useBus(this.model.bus, DESCRIPTION_CHANGED, ({ detail: field }) => {
            this.descriptionField = field;
            this.scheduleDescriptionSave();
        });
        const busService = useService("bus_service");
        const onDescriptionUpdated = ({ id, revision }) => {
            const record = this.model.root;
            if (record?.resId === id && revision > record.descriptionRevision) {
                this.notifyExternalDescriptionUpdate();
            }
        };
        busService.subscribe(DESCRIPTION_UPDATED, onDescriptionUpdated);
        onWillDestroy(() => {
            busService.unsubscribe(DESCRIPTION_UPDATED, onDescriptionUpdated);
            browser.clearTimeout(this.descriptionSaveTimer);
            this.closeExternalUpdate?.();
            this.closeSaveWarning?.();
        });
    }

    get hasPendingDescription() {
        const record = this.model.root;
        return (
            record?.isSavedPersonalTodo &&
            (record.hasDescriptionChange ||
                (this.descriptionField?.props.record === record && this.descriptionField.isDirty))
        );
    }

    scheduleDescriptionSave() {
        if (this.hasPendingDescription && !this.descriptionSaveTimer && !this.savingDescription) {
            this.descriptionSaveTimer = browser.setTimeout(
                () => this.saveDescription(),
                AUTOSAVE_INTERVAL
            );
        }
    }

    async saveDescription() {
        this.descriptionSaveTimer = undefined;
        if (!this.hasPendingDescription) {
            return;
        }
        if (this.offlinePlugin.isOffline()) {
            this.warnDescriptionUnsaved(_t("Reconnect to save your To-Do edits."));
            return;
        }
        this.savingDescription = true;
        let saved;
        try {
            saved = await this.model.root.save({
                onError: (error) => {
                    this.warnDescriptionUnsaved(error.data.message);
                    return false;
                },
            });
        } finally {
            this.savingDescription = false;
        }
        if (saved) {
            this.closeSaveWarning?.();
            this.scheduleDescriptionSave();
        }
    }

    notifyExternalDescriptionUpdate() {
        this.closeExternalUpdate?.();
        this.closeExternalUpdate = this.notifications.add(
            this.hasPendingDescription
                ? _t("Copy your unsaved edits before reloading to see the new description.")
                : _t("Reload the card to see the new description. Earlier saves are in Version History."),
            { title: _t("To-Do updated elsewhere"), type: "info", sticky: true }
        );
    }

    warnDescriptionUnsaved(message) {
        this.closeSaveWarning?.();
        this.closeSaveWarning = this.notifications.add(message, {
            title: _t("To-Do edits are unsaved"),
            type: "warning",
            sticky: true,
        });
    }

    beforeUnload(event) {
        if (this.hasPendingDescription || this.savingDescription) {
            event.preventDefault();
            event.returnValue = "Unsaved changes";
            return;
        }
        return super.beforeUnload(event);
    }
}

registry.category("fields").add("todo_autosave_html", { ...htmlField, component: TodoDescriptionField });
registry.category("views").add("todo_autosave_form", {
    ...todoFormView,
    Model: TodoModel,
    Controller: TodoAutosaveController,
});
