import json
import os
from unittest.mock import patch

from odoo.modules.neutralize import neutralize_database
from odoo.tests import HttpCase, tagged


@tagged("-at_install", "post_install")
class TestEnvironmentBannerBrowser(HttpCase):
    def test_only_nonproduction_marks_the_backend(self) -> None:
        for lane, prefix, navbar_color in (
            ("preview", "PREVIEW", "rgb(154, 65, 0)"),
            ("testing", "TESTING", "rgb(165, 29, 45)"),
            ("testing ", "TESTING", "rgb(165, 29, 45)"),
            ("unknown", "UNKNOWN", "rgb(154, 65, 0)"),
            ("", "NON-PRODUCTION", "rgb(154, 65, 0)"),
            ("prod", "", None),
        ):
            with (
                self.subTest(lane=lane),
                patch.dict(os.environ, {"PLATFORM_INSTANCE": lane, "LAUNCHPLANE_ORIGIN": "https://launchplane.example"}),
            ):
                self.browser_js(
                    "/odoo/apps",
                    f"""
                    (async () => {{
                        await new Promise(requestAnimationFrame);
                        const prefix = {json.dumps(prefix)};
                        const expectedColor = {json.dumps(navbar_color)};
                        const navbar = document.querySelector(".o_main_navbar");
                        const expectedTitle = prefix ? prefix + " - Apps" : "Apps";
                        if (document.title !== expectedTitle) {{
                            throw new Error("Unexpected tab title: " + document.title);
                        }}
                        const style = getComputedStyle(navbar);
                        const marked = Boolean(style.getPropertyValue("--EnvironmentNavBar-background"));
                        if (marked !== Boolean(prefix) || (prefix && style.backgroundColor !== expectedColor)) {{
                            throw new Error("Unexpected navbar color: " + style.backgroundColor);
                        }}
                        if (prefix && getComputedStyle(navbar.querySelector(".o_menu_brand")).color !== "rgb(255, 255, 255)") {{
                            throw new Error("Navbar text should be white on the warning color");
                        }}
                        const banner = document.querySelector(".environment-banner");
                        if (Boolean(banner) !== Boolean(prefix)) {{
                            throw new Error("Environment banner visibility is incorrect");
                        }}
                        if (banner && !banner.textContent.includes("This is not production. Data you enter here can be lost.")) {{
                            throw new Error("Environment banner is missing the data loss warning");
                        }}
                        if (banner) {{
                            const bounds = banner.getBoundingClientRect();
                            if (!banner.checkVisibility() || bounds.height === 0 || bounds.top < 0 ||
                                bounds.bottom > window.innerHeight) {{
                                throw new Error("The banner is outside the visible page");
                            }}
                        }}
                        if ({json.dumps(lane != "testing")}) {{
                            const passKey = "environment_banner.review_pass";
                            localStorage.setItem(passKey, "example-pass");
                            const nativeFetch = window.fetch;
                            let asked = false;
                            window.fetch = (url, options) => {{
                                if (String(url) === "https://launchplane.example/client-bar") {{
                                    asked = true;
                                    return Promise.resolve(Response.json({{ version: 1, stage: "ended" }}));
                                }}
                                return nativeFetch(url, options);
                            }};
                            window.dispatchEvent(new Event("focus"));
                            if (asked || document.querySelector(".o_client_release_bar")) {{
                                throw new Error("Release review enabled outside the exact Testing lane");
                            }}
                            localStorage.removeItem(passKey);
                        }}
                        console.log("test successful");
                    }})();
                    """,
                    ready="Boolean(document.querySelector('.o_menu_brand')) && document.title.endsWith('Apps')",
                    login="admin",
                )

    def test_neutralized_database_shows_one_warning_per_page(self) -> None:
        neutralize_database(self.env.cr)
        self.env.invalidate_all()
        self.env.transaction.invalidate_ormcache("templates")
        with patch.dict(os.environ, {"PLATFORM_INSTANCE": "testing"}):
            self.browser_js(
                "/web/login",
                """
                if (!document.querySelector("#oe_neutralize_banner")?.checkVisibility() ||
                    document.querySelector(".environment-banner")) {
                    throw new Error("Expected Odoo's neutralized warning alone on sign-in");
                }
                console.log("test successful");
                """,
            )
            self.browser_js(
                "/odoo/apps",
                """
                if (!document.querySelector(".environment-banner")?.checkVisibility()) {
                    throw new Error("The backend warning is missing");
                }
                const nativeWarning = document.querySelector("#oe_neutralize_banner");
                if (!nativeWarning || nativeWarning.checkVisibility()) {
                    throw new Error(nativeWarning ? "Both backend warnings are visible" : "Odoo's warning is missing");
                }
                console.log("test successful");
                """,
                ready="Boolean(document.querySelector('.environment-banner'))",
                login="admin",
            )
