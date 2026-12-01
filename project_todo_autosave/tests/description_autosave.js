async (taskId, editorSelector) => {
    const description = document.querySelector(editorSelector);
    const item = description.querySelector("li");
    const { left, top, height } = item.getBoundingClientRect();
    for (const type of ["mousedown", "mouseup", "click"]) {
        item.dispatchEvent(
            new MouseEvent(type, {
                bubbles: true,
                clientX: left - 10,
                clientY: top + height / 2,
                detail: 1,
            })
        );
    }
    if (!item.classList.contains("o_checked")) {
        throw new Error("The checklist box did not tick");
    }
    description.focus();
    window.getSelection().collapse(description.querySelector("p").firstChild, "Notes:".length);
    const note = " Stock inspected.";
    document.execCommand("insertText", false, note);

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
        if (result[0].description.includes(note) && result[0].description.includes("o_checked")) {
            if (document.activeElement !== description) {
                throw new Error("Saving moved focus out of the editor");
            }
            console.log("test successful");
            return;
        }
        await new Promise((resolve) => setTimeout(resolve, 150));
    }
    throw new Error("The tick and note were not saved while the editor stayed focused");
}
