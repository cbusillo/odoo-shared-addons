async (taskId, editorSelector) => {
    async function waitForSavedDescription(predicate, failure) {
        const deadline = performance.now() + 8000;
        while (performance.now() < deadline) {
            const response = await fetch("/web/dataset/call_kw/project.task/read", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    jsonrpc: "2.0",
                    method: "call",
                    params: {
                        model: "project.task",
                        method: "read",
                        args: [[taskId], ["description"]],
                        kwargs: {},
                    },
                }),
            });
            const { result, error } = await response.json();
            if (error) {
                throw new Error(error.message);
            }
            if (predicate(result[0].description)) {
                if (document.activeElement !== document.querySelector(editorSelector)) {
                    throw new Error("Saving moved focus out of the editor");
                }
                return;
            }
            await new Promise((resolve) => setTimeout(resolve, 150));
        }
        throw new Error(failure);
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

    const description = document.querySelector(editorSelector);
    window.getSelection().collapse(description.querySelector("p").firstChild, "Notes:".length);
    const note = " Stock inspected.";
    document.execCommand("insertText", false, note);
    await waitForSavedDescription(
        (html) => html.includes("o_checked") && html.includes(note),
        "The note was not saved while the editor stayed focused"
    );
    console.log("test successful");
}
