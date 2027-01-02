import { defineMailModels } from "@mail/../tests/mail_test_helpers";
import { animationFrame, expect, mockMatchMedia, mockUserAgent, test } from "@odoo/hoot";
import { Component, xml } from "@odoo/owl";
import "@house_standard/ios_app_viewport";
import { mountWithCleanup, patchWithCleanup } from "@web/../tests/web_test_helpers";
import { browser } from "@web/core/browser/browser";

defineMailModels();

class Form extends Component {
    static template = xml`<textarea/><div class="modal"/>`;
}

async function mountOnDevice(userAgent, displayMode) {
    mockUserAgent(userAgent);
    mockMatchMedia({ "display-mode": displayMode });
    const viewport = Object.assign(new EventTarget(), {
        width: 800,
        height: 600,
        offsetTop: 0,
        scale: 1,
    });
    patchWithCleanup(browser, {
        visualViewport: viewport,
        scrollTo: () => expect.step("page put back"),
    });
    await mountWithCleanup(Form);
    patchWithCleanup(document.querySelector("textarea"), {
        scrollIntoView: () => expect.step("field revealed"),
    });
    return async (changes, event = "resize") => {
        Object.assign(viewport, changes);
        viewport.dispatchEvent(new Event(event));
        await animationFrame();
    };
}

function visibleHeight() {
    return document.documentElement.style.getPropertyValue("--o-visible-height");
}

test("the installed iOS app keeps its page and focused field in the visible area", async () => {
    const changeViewport = await mountOnDevice("ios", "standalone");
    expect(visibleHeight()).toBe("600px");
    expect.verifySteps(["page put back"]);

    document.querySelector("textarea").focus();
    await changeViewport({ height: 300 });
    expect(visibleHeight()).toBe("300px");
    expect(getComputedStyle(document.querySelector(".modal")).height).toBe("300px");
    expect.verifySteps(["page put back", "field revealed"]);

    await changeViewport({ offsetTop: 100 }, "scroll");
    expect.verifySteps(["page put back"]);

    await changeViewport({ height: 150, scale: 2 });
    expect(visibleHeight()).toBe("300px");
    expect.verifySteps([]);

    screen.orientation.dispatchEvent(new Event("change"));
    expect("textarea").not.toBeFocused();

    document.querySelector("textarea").focus();
    document.dispatchEvent(new Event("visibilitychange"));
    expect("textarea").toBeFocused();

    patchWithCleanup(document, { hidden: true });
    document.dispatchEvent(new Event("visibilitychange"));
    expect("textarea").not.toBeFocused();
});

for (const [userAgent, displayMode] of [
    ["ios", "browser"],
    ["android", "standalone"],
    ["linux", "standalone"],
]) {
    test(`${userAgent} in ${displayMode} display mode keeps its usual page`, async () => {
        const changeViewport = await mountOnDevice(userAgent, displayMode);
        document.querySelector("textarea").focus();
        await changeViewport({ height: 300 });
        screen.orientation.dispatchEvent(new Event("change"));

        expect(visibleHeight()).toBe("");
        expect("textarea").toBeFocused();
        expect.verifySteps([]);
    });
}
