async function checkHierarchy(test, ids) {
    const select = (selector) => document.querySelector(selector);
    const card = (id) => select(`.o_hierarchy_d3_card[data-record-id="${id}"]`);
    const allCards = () => [...document.querySelectorAll(".o_hierarchy_d3_card")];
    const transform = () => select(".o_hierarchy_d3_canvas g.chart").getAttribute("transform");
    const exportButton = () =>
        [...document.querySelectorAll(".o_hierarchy_d3_toolbar button")].find(
            (button) => button.textContent.trim() === "Export PNG",
        );
    const fitButton = () => select('button[aria-label="Fit chart"]');
    const zoomButton = () => select('button[aria-label="Zoom in"]');
    const layoutSelector = ".o_hierarchy_d3_layout";
    const canvas = select(".o_hierarchy_d3_canvas");
    const insideCanvas = (element) => {
        const box = element.getBoundingClientRect();
        const view = canvas.getBoundingClientRect();
        return (
            box.left >= view.left &&
            box.right <= view.right &&
            box.top >= view.top &&
            box.bottom <= view.bottom
        );
    };

    const toggle = (id) => card(id)?.parentElement.querySelector(".node-button-g");
    const click = (element) => element.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    const assert = (condition, message) => {
        if (!condition) {
            throw new Error(message);
        }
    };

    async function waitFor(predicate, message) {
        const deadline = performance.now() + 8000;
        while (performance.now() < deadline) {
            if (predicate()) {
                return;
            }
            await new Promise((resolve) => setTimeout(resolve, 25));
        }
        throw new Error(message);
    }

    async function checkPng(direction) {
        const originalClick = HTMLAnchorElement.prototype.click;
        let pngUrl;
        HTMLAnchorElement.prototype.click = function () {
            if (this.download === "hierarchy.png") {
                pngUrl = this.href;
            } else {
                originalClick.call(this);
            }
        };
        try {
            click(exportButton());
            await waitFor(() => pngUrl, `The ${direction} chart did not offer a PNG download`);
            const bitmap = new Image();
            bitmap.src = pngUrl;
            await bitmap.decode();
            assert(
                pngUrl.startsWith("data:image/png;base64,") &&
                    bitmap.width > 1 &&
                    bitmap.height > 1,
                `Export did not render a PNG bitmap in the ${direction} layout`,
            );
            return bitmap.width / bitmap.height;
        } finally {
            HTMLAnchorElement.prototype.click = originalClick;
        }
    }

    await waitFor(() => allCards().length, "The opted-in native action did not render the chart");
    if (test === "small") {
        assert(allCards().length === ids.count, "The small chart did not open with every card");
        assert(allCards().every(insideCanvas), "The small chart did not fit on opening");
        const opening = transform();
        click(fitButton());
        assert(transform() === opening, "The small chart did not open at its fitted view");
        console.log("test successful");
        return;
    }
    if (test === "limit") {
        assert(allCards().length === 200, "The tree exceeded its record limit");
        assert(card(ids.first) && !card(ids.last), "The record ID tie-breaker changed");
        assert(
            select(".o_hierarchy_d3_limit")?.textContent.includes("200"),
            "The chart hid truncation",
        );
        const layoutButton = select(layoutSelector);
        for (const direction of ["top", "left"]) {
            if (direction === "left") {
                click(layoutButton);
            }
            const manager = card(ids.manager);
            await waitFor(() => {
                const box = manager.getBoundingClientRect();
                const view = canvas.getBoundingClientRect();
                const name = manager.querySelector("text");
                const screenFontSize =
                    Number(name.getAttribute("font-size")) * name.getScreenCTM().a;
                const nearLeadingEdge =
                    direction === "top"
                        ? box.top - view.top < box.height
                        : box.left - view.left < box.width;
                const centeredAcross =
                    direction === "top"
                        ? Math.abs(box.left + box.width / 2 - view.left - view.width / 2) < 1
                        : Math.abs(box.top + box.height / 2 - view.top - view.height / 2) < 1;
                return (
                    screenFontSize >= 9.9 &&
                    insideCanvas(manager) &&
                    nearLeadingEdge &&
                    centeredAcross
                );
            }, `The ${direction} opening did not show the first manager at readable size`);
            assert(
                !allCards().every(insideCanvas),
                "The oversized chart did not extend beyond the canvas",
            );
            click(fitButton());
            assert(allCards().every(insideCanvas), `Fit clipped a card in the ${direction} layout`);
        }
        click(exportButton());
        await waitFor(
            () => select(".o_notification")?.textContent.includes("too large"),
            "Export should explain when the forest is too large for a legible bitmap",
        );
        console.log("test successful");
        return;
    }

    assert(allCards().length === 5, "A focused action replaced the permission-filtered forest");
    assert(
        card(ids.child)?.querySelector('rect[stroke-width="2.5"]'),
        "The action target was not highlighted",
    );
    assert(card(ids.root) && card(ids.second) && card(ids.detached), "A visible root is missing");
    assert(
        !card(ids.protected) && !card(ids.excluded) && !card(ids.inactive),
        "An excluded record was charted",
    );
    assert(
        !select(".o_hierarchy_d3_canvas").textContent.includes("Restricted synthetic tag"),
        "The hidden parent leaked through a chart label",
    );
    assert(
        document.querySelectorAll('.o_hierarchy_d3_canvas path.link[display="inline"]').length ===
            2,
        "The chart linked separate roots",
    );
    const layoutButton = select(layoutSelector);
    const initialLayoutLabel = layoutButton.textContent.trim();

    let topPngAspect;
    for (const direction of ["top", "left"]) {
        if (direction === "left") {
            if (!card(ids.grandchild)) {
                click(toggle(ids.child));
                await waitFor(() => card(ids.grandchild), "The grandchild branch did not open");
            }
            click(toggle(ids.child));
            await waitFor(() => !card(ids.grandchild), "The grandchild branch did not close");
            click(zoomButton());
            click(layoutButton);
            await waitFor(
                () => layoutButton.textContent.trim() !== initialLayoutLabel,
                "The layout button did not offer to switch back",
            );
            assert(
                card(ids.child) && !card(ids.grandchild),
                "Changing directions altered open branches",
            );
            const switched = transform();
            click(fitButton());
            assert(transform() === switched, "Changing directions did not fit the chart");
        }
        click(toggle(ids.root));
        await waitFor(() => !card(ids.child), `Collapse did not hide the ${direction} child`);
        click(toggle(ids.root));
        await waitFor(() => {
            const child = card(ids.child)?.getBoundingClientRect();
            const parent = card(ids.root).getBoundingClientRect();
            return (
                child &&
                (direction === "top" ? child.top > parent.bottom : child.left > parent.right)
            );
        }, `The expanded child did not follow its parent in the ${direction} layout`);
        click(toggle(ids.root));
        await waitFor(() => !card(ids.child), `The ${direction} child stayed expanded`);

        const find = select('input[aria-label="Find in chart"]');
        find.value = "Limes";
        find.dispatchEvent(new Event("input", { bubbles: true }));
        await waitFor(
            () => select(".o_hierarchy_d3_matches button"),
            `Find did not return the hidden ${direction} child`,
        );
        click(select(".o_hierarchy_d3_matches button"));
        await waitFor(
            () => card(ids.child)?.querySelector('rect[stroke-width="2.5"]'),
            `Find did not reveal and highlight the ${direction} match`,
        );
        await waitFor(() => {
            const match = card(ids.child).getBoundingClientRect();
            const view = canvas.getBoundingClientRect();
            return (
                insideCanvas(card(ids.child)) &&
                Math.abs(match.left + match.width / 2 - (view.left + view.width / 2)) < 1 &&
                Math.abs(match.top + match.height / 2 - (view.top + view.height / 2)) < 1
            );
        }, `Find did not center the match in the ${direction} layout`);

        click(fitButton());
        const fitted = transform();
        assert(allCards().every(insideCanvas), `Fit clipped a card in the ${direction} layout`);
        click(zoomButton());
        assert(transform() !== fitted, `Zoom did not change the ${direction} transform`);
        click(fitButton());
        assert(transform() === fitted, `Fit did not restore the ${direction} bounds`);
        const pngAspect = await checkPng(direction);
        if (direction === "top") {
            topPngAspect = pngAspect;
        } else {
            assert(
                pngAspect < topPngAspect,
                "The left layout PNG did not reflect the taller chart",
            );
        }
    }

    click(zoomButton());
    const zoomed = transform();
    const viewport = canvas.querySelector(".svg-chart-container");
    const initialHeight = viewport.getAttribute("height");
    canvas.style.minHeight = `${canvas.clientHeight + 32}px`;
    await waitFor(
        () => viewport.getAttribute("height") !== initialHeight,
        "The SVG did not follow the available space",
    );
    assert(transform() === zoomed, "Resizing reset the user's zoom");

    click(select(".o_searchview_dropdown_toggler"));
    const filter = () =>
        [...document.querySelectorAll(".o_filter_menu .o_menu_item")].find(
            (item) => item.textContent.trim() === "Only limes",
        );
    await waitFor(filter, "The native search filter is missing");
    click(filter());
    await waitFor(
        () => allCards().length === 1 && card(ids.child),
        "The native search filter did not narrow the chart",
    );

    card(ids.child).focus();
    card(ids.child).dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    await waitFor(
        () =>
            select('.o_form_view [name="name"] input')?.value === "Limes" ||
            select('.o_form_view [name="name"]')?.textContent.trim() === "Limes",
        "The native action did not open the selected tag",
    );
    console.log("test successful");
}
