async (taskId, editorSelector, scenario) => {
    function rpc(method, args) {
        return fetch(`/web/dataset/call_kw/project.task/${method}`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                jsonrpc: "2.0",
                method: "call",
                params: { model: "project.task", method, args, kwargs: {} },
            }),
        })
            .then((response) => response.json())
            .then(({ result, error }) => {
                if (error) {
                    throw new Error(error.message);
                }
                return result;
            });
    }

    async function waitFor(predicate, failure) {
        const deadline = performance.now() + 8000;
        while (performance.now() < deadline) {
            if (await predicate()) {
                return;
            }
            await new Promise((resolve) => setTimeout(resolve, 150));
        }
        throw new Error(failure);
    }

    async function savedDescription() {
        const [task] = await rpc("read", [[taskId], ["description"]]);
        return task.description;
    }

    async function readRevision() {
        const [task] = await rpc("read", [[taskId], ["html_field_history_metadata"]]);
        return task.html_field_history_metadata?.description?.[0]?.revision_id ?? 0;
    }

    function typeNote(note) {
        const paragraph = document.querySelector(editorSelector + " p");
        window.getSelection().collapse(paragraph, paragraph.childNodes.length);
        document.execCommand("insertText", false, note);
    }

    function findSaveWarning() {
        return document.querySelector(".o_notification:has(.o_notification_bar.bg-warning)");
    }

    function hasDraft() {
        return document.querySelector(".o_form_status_indicator_buttons:not(.invisible)");
    }

    async function discardDraft() {
        document.querySelector(".o_form_status_indicator .o_form_button_cancel").click();
        await waitFor(
            () => !hasDraft(),
            "The test draft stayed dirty after discard"
        );
    }

    async function saveOnUnload(note, expectedRevision) {
        let beacon;
        const sendBeacon = navigator.sendBeacon;
        navigator.sendBeacon = function (url, body) {
            const queued = sendBeacon.call(this, url, body);
            if (queued && url.endsWith("/project.task/web_save")) {
                beacon = body.text().then(JSON.parse);
            }
            return queued;
        };
        try {
            const closing = new Event("beforeunload", { cancelable: true });
            window.dispatchEvent(closing);
            if (!closing.defaultPrevented) {
                throw new Error("The unsaved draft did not protect the tab from closing");
            }
            if (!beacon) {
                throw new Error("Closing with an unsaved edit did not queue Odoo's save beacon");
            }
            const { params } = await beacon;
            if (
                !params.args[1].description.includes(note) ||
                params.kwargs.context.todo_description_revision !== expectedRevision ||
                params.kwargs.context.todo_description_editor !== true
            ) {
                throw new Error("The urgent save omitted the edit or its editor revision");
            }
            return params.args[1];
        } finally {
            navigator.sendBeacon = sendBeacon;
        }
    }

    function deferFirstAutosaveResponse() {
        const addEventListener = XMLHttpRequest.prototype.addEventListener;
        return new Promise((resolve) => {
            XMLHttpRequest.prototype.addEventListener = function (type, listener, options) {
                if (type !== "load") {
                    return addEventListener.call(this, type, listener, options);
                }
                return addEventListener.call(
                    this,
                    type,
                    function (event) {
                        if (!this.responseURL.includes("/project.task/web_save")) {
                            return listener.call(this, event);
                        }
                        XMLHttpRequest.prototype.addEventListener = addEventListener;
                        resolve(() => listener.call(this, event));
                    },
                    options
                );
            };
        });
    }

    const replacement = "<p>Agent updated the description.</p>";
    if (scenario === "rejected") {
        await rpc("write", [[taskId], { description: replacement }]);
        typeNote(" First blocked edit.");
        await waitFor(findSaveWarning, "The first rejected save did not warn");
        findSaveWarning().querySelector(".o_notification_close").click();
        await waitFor(() => !findSaveWarning(), "The first warning did not close");
        typeNote(" Second blocked edit.");
        await waitFor(findSaveWarning, "The next edit did not warn after the rejected save");
        if ((await savedDescription()) !== replacement) {
            throw new Error("A rejected save changed the stored description");
        }
        if (!document.querySelector(editorSelector).textContent.includes("Second blocked edit.")) {
            throw new Error("The rejected draft disappeared from the editor");
        }
        await discardDraft();
    } else if (scenario === "urgent_overlap") {
        const expectedRevision = await readRevision();
        const response = deferFirstAutosaveResponse();
        typeNote(" Earlier autosave.");
        const release = await response;
        await rpc("write", [[taskId], { description: replacement }]);
        const draft = " New edit before closing.";
        typeNote(draft);
        await new Promise(requestAnimationFrame);
        await saveOnUnload(draft, expectedRevision);
        release();
        await waitFor(findSaveWarning, "The restored draft did not warn after the earlier save settled");
        if (
            (await savedDescription()) !== replacement ||
            !document.querySelector(editorSelector).textContent.includes(draft)
        ) {
            throw new Error("The earlier response cleared the newer draft");
        }
        await discardDraft();
    } else if (scenario === "urgent" || scenario === "urgent_stale") {
        const note = " Leaving before autosave.";
        const expectedRevision = await readRevision();
        const draftTitle = "Staff's unsaved title";
        if (scenario === "urgent_stale") {
            await rpc("write", [[taskId], { description: replacement }]);
            const title = document.querySelector('.o_field_widget[name="name"] textarea');
            title.focus();
            title.select();
            document.execCommand("insertText", false, draftTitle);
            title.blur();
        }
        typeNote(note);
        await new Promise(requestAnimationFrame);
        const urgentChanges = await saveOnUnload(note, expectedRevision);
        if (scenario === "urgent_stale") {
            await waitFor(findSaveWarning, "Staying after a stale urgent save did not warn");
            if (
                (await savedDescription()) !== replacement ||
                !document.querySelector(editorSelector).textContent.includes(note)
            ) {
                throw new Error("The stale urgent save lost the newer value or the draft");
            }
            const pendingChanges = await saveOnUnload(note, expectedRevision);
            if (urgentChanges.name !== draftTitle || pendingChanges.name !== draftTitle) {
                throw new Error("Choosing to stay lost the pending title change");
            }
            if (!hasDraft()) {
                throw new Error("The stale draft was cleared");
            }
            await discardDraft();
        } else {
            await waitFor(
                async () => (await savedDescription()).includes(note),
                "The urgent edit was lost"
            );
            await waitFor(
                () => !hasDraft(),
                "The urgent save stayed dirty after confirmation"
            );
        }
    } else {
        async function waitForSavedDescription(predicate, failure) {
            await waitFor(async () => predicate(await savedDescription()), failure);
            if (document.activeElement !== document.querySelector(editorSelector)) {
                throw new Error("Saving moved focus out of the editor");
            }
        }

        const item = document.querySelector(editorSelector + " li");
        const { left, top, height } = item.getBoundingClientRect();
        item.dispatchEvent(
            new MouseEvent("mousedown", {
                bubbles: true,
                clientX: left - 10,
                clientY: top + height / 2,
                detail: 1,
            })
        );
        if (!item.classList.contains("o_checked")) {
            throw new Error("The checklist box did not tick");
        }
        await waitForSavedDescription(
            (html) => html.includes("o_checked"),
            "The tick was not saved while the editor stayed focused"
        );

        const note = " Stock inspected.";
        typeNote(note);
        await waitForSavedDescription(
            (html) => html.includes("o_checked") && html.includes(note),
            "The note was not saved while the editor stayed focused"
        );
    }
    console.log("test successful");
}
