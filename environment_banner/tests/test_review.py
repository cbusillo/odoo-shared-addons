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
                "/odoo",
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
                    let answer = {
                        version: 1, stage: "ready", says: "New version ready", at: null,
                        changes: [
                            {text: "<em>Plain text</em>", path: null},
                            {text: "Open the Apps screen", path: "/odoo/apps"},
                            {text: "Other site", path: "//other.example"},
                        ],
                        window: "https://launchplane.example/release-reviews/42",
                    };
                    window.fetch = (url, options) => {
                        if (String(url) !== "https://launchplane.example/client-bar") {
                            return nativeFetch(url, options);
                        }
                        calls++;
                        check(options.headers.Authorization === "Bearer example-pass" &&
                            options.credentials === "omit", "Review request lost its browser-only authorization");
                        return Promise.resolve(Response.json(answer));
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
                    document.querySelector(".o_main_navbar").click();
                    await wait(() => !find(".o_client_release_changes"));

                    const opened = [];
                    window.open = (...args) => opened.push(args);
                    for (const button of bar().querySelectorAll(".btn-primary, .btn-secondary")) {
                        button.click();
                    }
                    check(opened.length === 2 && opened.every(([url, target, features]) =>
                        url === answer.window && target === "_blank" && features.includes("noopener")),
                        "Review actions did not directly open the protected Launchplane window");

                    const ready = answer;
                    answer = {...ready, window: "https://other.example/release-reviews/42"};
                    focus();
                    await wait(() => bar().querySelectorAll("button").length === 1);
                    answer = {...ready, version: 2};
                    focus();
                    await wait(() => !bar());
                    check(localStorage.getItem(passKey), "Temporary failure discarded the pass");
                    answer = ready;
                    focus();
                    await wait(bar);
                    check(!find(".o_client_release_changes"), "Seen list reopened");

                    answer = {...ready, stage: "going", says: "Going live now", changes: []};
                    focus();
                    await wait(() => bar()?.textContent.includes("Going live now"));
                    const going = answer;
                    answer = {...going, version: 2};
                    await wait(() => !bar());
                    answer = {...going, stage: "live", says: "Live since", at: "2026-12-26T23:00:00+00:00"};
                    await wait(() => bar()?.textContent.includes("Live since"));
                    bar().querySelector(".btn-close").click();
                    await wait(() => !bar());
                    focus();
                    await new Promise((resolve) => setTimeout(resolve, 100));
                    check(!bar(), "Closed release returned on focus");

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
