import { markRaw, onWillDestroy } from "@odoo/owl";
import { htmlField } from "@html_editor/fields/html_field";
import { todoFormView } from "@project_todo/views/todo_form/todo_form_view";
import { browser } from "@web/core/browser/browser";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useBus, useService } from "@web/core/utils/hooks";

const AUTOSAVE_IDLE_DELAY = 1000;
const AUTOSAVE_MAX_DELAY = 5000;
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

    get context() {
        return this.descriptionSave?.context ?? super.context;
    }

    async _save(options) {
        if (!this.isSavedPersonalTodo) {
            return super._save(options);
        }
        const activeSave = this.descriptionSave;
        const save = activeSave ?? markRaw({ resId: this.resId });
        this.descriptionSave = save;
        if (this.hasDescriptionChange) {
            save.context ??= {
                ...super.context,
                todo_description_revision: this.descriptionRevision,
                todo_description_editor: true,
            };
        }
        const urgentDraft =
            this.model._urgentSave && this.hasDescriptionChange && this.dirty
                ? this._changes
                : undefined;
        const draftData = this.data;
        try {
            const saved = super._save(options);
            if (
                urgentDraft &&
                this._changes !== urgentDraft &&
                !this.dirty &&
                this.data === draftData
            ) {
                this._changes = urgentDraft;
                this.dirty = true;
                if (activeSave) {
                    save.urgentDraft = urgentDraft;
                }
            }
            return await saved;
        } finally {
            if (!activeSave) {
                this.descriptionSave = undefined;
                if (save.urgentDraft && this.resId === save.resId && !this.hasDescriptionChange) {
                    this._applyChanges(save.urgentDraft);
                    this.dirty = true;
                }
            }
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
            this.descriptionField = undefined;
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
        const record = this.model.root;
        if (!this.hasPendingDescription || this.savingDescription) {
            return;
        }
        if (this.failedDescriptionSave?.record === record) {
            this.warnDescriptionUnsaved(this.failedDescriptionSave.message);
            return;
        }
        this.descriptionSaveDeadline ??= Date.now() + AUTOSAVE_MAX_DELAY;
        browser.clearTimeout(this.descriptionSaveTimer);
        const delay = Math.min(AUTOSAVE_IDLE_DELAY, this.descriptionSaveDeadline - Date.now());
        this.descriptionSaveTimer = browser.setTimeout(() => this.saveDescription(), delay);
    }

    async saveDescription() {
        this.descriptionSaveDeadline = undefined;
        if (!this.hasPendingDescription) {
            return;
        }
        const record = this.model.root;
        this.savingDescription = true;
        let saved;
        let message = _t("Check any highlighted fields, then click Save to retry.");
        try {
            saved = await record.save({
                onError: (error) => {
                    message = error.data.message;
                    return false;
                },
            });
        } finally {
            this.savingDescription = false;
        }
        if (saved) {
            this.scheduleDescriptionSave();
        } else {
            this.failedDescriptionSave = { record, message };
            this.warnDescriptionUnsaved(message);
        }
    }

    async onRecordSaved(record, changes) {
        await super.onRecordSaved(record, changes);
        this.resetDescriptionSaveWarning();
    }

    async discard() {
        await super.discard();
        this.resetDescriptionSaveWarning();
    }

    resetDescriptionSaveWarning() {
        this.failedDescriptionSave = undefined;
        this.closeSaveWarning?.();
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
            title: _t("To-Do changes weren't saved"),
            type: "warning",
            sticky: true,
        });
    }

    beforeUnload(event) {
        if (this.hasPendingDescription || this.savingDescription) {
            event.preventDefault();
            event.returnValue = "Unsaved changes";
            this.scheduleDescriptionSave();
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
