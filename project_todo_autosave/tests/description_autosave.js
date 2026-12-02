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

    function typeNote(note) {
        const paragraph = document.querySelector(editorSelector + " p");
        window.getSelection().collapse(paragraph, paragraph.childNodes.length);
        document.execCommand("insertText", false, note);
    }

    function findSaveWarning() {
        return Array.from(document.querySelectorAll(".o_notification")).find((notification) =>
            notification.textContent.includes("To-Do edits are unsaved")
        );
    }

    if (scenario === "rejected") {
        const replacement = "<p>Agent updated the description.</p>";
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
        const discard = ".o_form_status_indicator .o_form_button_cancel";
        await waitFor(() => document.querySelector(discard), "The draft has no discard action");
        document.querySelector(discard).click();
        await waitFor(
            () => !document.querySelector(".o_form_dirty"),
            "The test draft stayed dirty after discard"
        );
    } else if (scenario === "urgent") {
        const note = " Leaving before autosave.";
        let beaconSent = false;
        const sendBeacon = navigator.sendBeacon;
        navigator.sendBeacon = function (url, body) {
            const queued = sendBeacon.call(this, url, body);
            beaconSent ||= queued && url.endsWith("/project.task/web_save");
            return queued;
        };
        try {
            typeNote(note);
            await new Promise(requestAnimationFrame);
            window.dispatchEvent(new Event("beforeunload", { cancelable: true }));
            if (!beaconSent) {
                throw new Error("Closing with an unsaved edit did not queue Odoo's save beacon");
            }
        } finally {
            navigator.sendBeacon = sendBeacon;
        }
        await waitFor(async () => (await savedDescription()).includes(note), "The urgent edit was lost");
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
