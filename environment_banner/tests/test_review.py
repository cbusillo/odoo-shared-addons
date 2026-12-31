import os
from unittest.mock import patch

from odoo.tests import HttpCase, tagged


@tagged("-at_install", "post_install")
class TestReleaseReview(HttpCase):
    def test_signed_out_arrival_stores_pass_and_stays_on_site(self) -> None:
        for lane in ("prod", "preview-543", "testing "):
            with self.subTest(lane=lane), patch.dict(os.environ, {"PLATFORM_INSTANCE": lane}):
                self.assertEqual(self.url_open("/environment_banner/review").status_code, 404)

        with patch.dict(os.environ, {"PLATFORM_INSTANCE": "testing"}):
            self.browser_js(
                "/web/login",
                r"""
                (async () => {
                    const frame = document.createElement("iframe");
                    document.body.append(frame);
                    for (const [to, expected] of [
                        ["/web/login?from=review", "/web/login?from=review"],
                        ["//other.example", "/odoo"],
                        ["/\\other.example", "/odoo"],
                        ["javascript:void(0)", "/odoo"],
                    ]) {
                        await new Promise((resolve) => {
                            frame.onload = () => {
                                if (frame.contentWindow.location.pathname !== "/environment_banner/review") {
                                    resolve();
                                }
                            };
                            const fragment = new URLSearchParams({ pass: "example-pass", to });
                            frame.src = "/environment_banner/review#" + fragment;
                        });
                        const url = new URL(frame.contentWindow.location.href);
                        const destination = new URL(url.searchParams.get("redirect") || url.href, location.origin);
                        if (
                            destination.origin !== location.origin ||
                            destination.pathname + destination.search !== expected ||
                            url.hash ||
                            url.href.includes("example-pass")
                        ) {
                            throw new Error("Arrival did not reach the expected clean login destination");
                        }
                        if (localStorage.getItem("environment_banner.review_pass") !== "example-pass") {
                            throw new Error("Login redirect lost the review pass");
                        }
                    }
                    console.log("test successful");
                })();
                """,
            )

    def test_review_bar_recovers_and_keeps_finished_release_closed(self) -> None:
        with patch.dict(os.environ, {"PLATFORM_INSTANCE": "testing", "LAUNCHPLANE_ORIGIN": "https://launchplane.example"}):
            self.browser_js(
                "/odoo/apps",
                """
                (async () => {
                    const passKey = "environment_banner.review_pass";
                    const find = (selector) => document.querySelector(selector);
                    const bar = () => find(".o_client_release_bar");
                    const check = (condition, message) => {
                        if (!condition) { throw new Error(message); }
                    };
                    const wait = async (condition) => {
                        const deadline = Date.now() + 8000;
                        while (!condition() && Date.now() < deadline) {
                            await new Promise((resolve) => setTimeout(resolve, 25));
                        }
                        check(condition(), "Review did not reach the expected state");
                    };
                    const focus = () => window.dispatchEvent(new Event("focus"));
                    const nativeFetch = window.fetch;
                    let calls = 0;
                    let held;
                    let answer = {
                        version: 1, stage: "ready", says: "New version ready", at: null,
                        changes: [
                            {text: "<em>Plain text</em>", path: null},
                            {text: "Open the Apps screen", path: "/odoo/apps"},
                            {text: "Other site", path: "//other.example"},
                        ],
                        review: 42,
                        accept: "https://launchplane.example/release-reviews/42/accept?to=",
                        reject: "https://launchplane.example/release-reviews/42/reject?to=",
                    };
                    window.fetch = (url, options) => {
                        if (String(url) !== "https://launchplane.example/client-bar") {
                            return nativeFetch(url, options);
                        }
                        calls++;
                        check(options.headers.Authorization === "Bearer example-pass" &&
                            options.credentials === "omit", "Review request lost its browser-only authorization");
                        return Promise.resolve(held).then(() => Response.json(answer));
                    };
                    check(!bar() && !calls, "Release visible without an arrival pass");
                    localStorage.setItem(passKey, "example-pass");
                    focus();
                    await wait(() => find(".o_client_release_changes"));
                    const list = find(".o_client_release_changes");
                    check(list.textContent.includes("<em>Plain text</em>") && !list.querySelector("em"),
                        "Change text was interpreted as markup");
                    check(list.querySelectorAll("a").length === 1 &&
                        list.querySelector("a").pathname === "/odoo/apps", "Unsafe change link");
                    let answerSecondTab;
                    held = new Promise((resolve) => { answerSecondTab = resolve; });
                    window.dispatchEvent(new StorageEvent("storage", {key: passKey, newValue: "example-pass"}));
                    await wait(() => !bar());
                    answerSecondTab();
                    await wait(() => bar() && !find(".o_client_release_changes"));
                    document.querySelector(".o_main_navbar").click();
                    await wait(() => !find(".o_client_release_changes"));

                    const actionButtons = () => Array.from(bar()?.querySelectorAll(".btn-primary, .btn-secondary") || []);
                    const press = (label) => actionButtons().find((button) => button.textContent === label).click();
                    const left = [];
                    navigation.addEventListener("navigate", (event) => {
                        if (new URL(event.destination.url).origin !== location.origin) {
                            left.push(event.destination.url);
                            event.preventDefault();
                        }
                    });
                    const formBus = odoo.__WOWL_DEBUG__.root.env.bus;
                    let askedForm = 0;
                    const unsaved = ({ detail }) => detail.push(async () => { askedForm++; return false; });
                    formBus.addEventListener("CLEAR-UNCOMMITTED-CHANGES", unsaved);
                    press("Accept");
                    await wait(() => askedForm);
                    await new Promise((resolve) => setTimeout(resolve, 100));
                    check(!left.length, "Left a form that could not be saved");
                    formBus.removeEventListener("CLEAR-UNCOMMITTED-CHANGES", unsaved);
                    for (const [label, address] of [["Accept", answer.accept], ["Reject", answer.reject]]) {
                        press(label);
                        await wait(() => left.length);
                        const here = location.pathname + location.search + location.hash;
                        check(left.length === 1 && left.pop() === address + encodeURIComponent(here),
                            label + " did not open its Launchplane address with the way back");
                    }

                    const ready = answer;
                    for (const [action, address] of [
                        ["accept", "https://other.example/release-reviews/42/accept"],
                        ["reject", "javascript:void(0)"],
                    ]) {
                        answer = {...ready, [action]: address};
                        focus();
                        await wait(() => bar() && !actionButtons().length);
                        check(bar().textContent.includes("New version"), "Invalid address hid the whole release");
                        answer = ready;
                        focus();
                        await wait(() => actionButtons().length === 2);
                    }
                    const legacy = {
                        version: 1, stage: ready.stage, says: ready.says, at: ready.at,
                        changes: ready.changes, window: "https://launchplane.example/release-reviews/42",
                    };
                    for (const malformed of [{...ready, version: 2}, {...ready, says: undefined}, legacy]) {
                        answer = malformed;
                        focus();
                        await wait(() => !bar());
                        check(localStorage.getItem(passKey), "Temporary failure discarded the pass");

                        answer = {
                            ...ready,
                            accept: ready.accept + "&source=testing",
                            reject: ready.reject + "&source=testing",
                        };
                        focus();
                        await wait(() => actionButtons().length === 2);
                        check(!find(".o_client_release_changes"), "Changed addresses reopened a seen review list");
                    }

                    const going = {
                        ...ready, stage: "going", says: "Going live now",
                        changes: [], accept: null, reject: null,
                    };
                    const backup = {...going, stage: "backup", says: "Waiting for another backup to finish"};
                    bar().querySelector(".o-dropdown-caret").click();
                    await wait(() => find(".o_client_release_changes"));
                    for (const status of [
                        {...ready, stage: "future", says: "Checking the new version", at: "2026-12-26T23:00:00+00:00"},
                        {...going, stage: "late", says: "It didn't start. The old version is still running."},
                        {...going, stage: "future", says: "The new version is answering", at: undefined},
                        backup,
                    ]) {
                        answer = status;
                        focus();
                        await wait(() => bar()?.textContent.trim() === status.says && !find(".o_client_release_changes"));
                        check(!bar().querySelector("button, a"), "A status offered a release action");
                    }
                    answer = going;
                    await wait(() => bar()?.textContent.includes("Going live now"));
                    answer = {...going, version: 2};
                    await wait(() => !bar());
                    answer = {...going, stage: "live", says: "Live since", at: "2026-12-26T23:00:00+00:00"};
                    await wait(() => bar()?.textContent.trim().startsWith(answer.says + " "));
                    bar().querySelector(".btn-close").click();
                    await wait(() => !bar());
                    focus();
                    await new Promise((resolve) => setTimeout(resolve, 100));
                    check(!bar(), "Closed release returned on focus");
                    answer = {...answer, review: 43};
                    focus();
                    await wait(() => bar()?.textContent.includes("Live since"));

                    answer = {...going, stage: "rejected", says: "Thanks, we got your answer.", review: 44};
                    focus();
                    await wait(() => bar()?.textContent.includes("Thanks, we got your answer."));
                    check(!localStorage.getItem(passKey), "Rejected release kept the pass");
                    focus();
                    await new Promise((resolve) => setTimeout(resolve, 100));
                    check(bar(), "Thanks disappeared before the Client left the page");
                    history.replaceState(history.state, "", "/odoo/another-screen");
                    formBus.trigger("ACTION_MANAGER:UI-UPDATED");
                    await wait(() => !bar());

                    localStorage.setItem(passKey, "example-pass");
                    answer = {version: 1, stage: "ended"};
                    focus();
                    await wait(() => !localStorage.getItem(passKey));
                    check(!bar(), "Ended release remained visible");
                    console.log("test successful");
                })();
                """,
                login="admin",
                ready="Boolean(document.querySelector('.o_menu_brand'))",
            )
