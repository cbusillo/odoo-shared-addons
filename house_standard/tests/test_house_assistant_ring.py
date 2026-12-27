import json
import os
from typing import TYPE_CHECKING
from unittest.mock import patch

from lxml import html
from odoo import Command
from odoo.tests import HttpCase, tagged
from odoo.tests.common import ChromeBrowser, new_test_user

ORIGIN = "https://launchplane.example"
NOTICE = "Nobody is listening right now. Please try again later."
ANSWER = "Yes, the sample order is ready to review."

if TYPE_CHECKING:
    import odoo


@tagged("-at_install", "post_install")
class TestHouseAssistantRing(HttpCase):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.assistant = cls.env.ref("house_standard.user_house_assistant")
        cls.staff = new_test_user(cls.env, login="assistant-ring-staff", groups="base.group_user", name="Sample Staff")
        cls.other_staff = new_test_user(cls.env, login="assistant-ring-other", groups="base.group_user")

    def _chat(self, user: "odoo.model.res_users") -> "odoo.model.discuss_channel":
        return self.env["discuss.channel"]._find_house_assistant_chat(user.partner_id, self.assistant.partner_id)

    @staticmethod
    def _post(
        chat: "odoo.model.discuss_channel", user: "odoo.model.res_users", body: str, message_type: str = "comment"
    ) -> "odoo.model.mail_message":
        return chat.with_user(user).sudo().message_post(body=body, message_type=message_type)

    def _rpc(self, path: str, **params: object) -> object:
        response = self.url_open(
            f"/house_standard/assistant/{path}",
            json={"jsonrpc": "2.0", "method": "call", "params": params, "id": 1},
        ).json()
        self.assertNotIn("error", response)
        return response.get("result")

    def _notices(self, chat: "odoo.model.discuss_channel") -> "odoo.model.mail_message":
        self.env.invalidate_all()
        return chat.message_ids.filtered(
            lambda message: message.subtype_id == self.env.ref("house_standard.mt_assistant_unavailable")
        )

    def test_notice_is_private_and_once_until_an_answer(self) -> None:
        with patch.dict(os.environ, PLATFORM_INSTANCE="testing", LAUNCHPLANE_ORIGIN=ORIGIN):
            other_company = self.env["res.company"].create({"name": "Assistant Test Company"})
            self.staff.write({"company_ids": [Command.set(other_company.ids)], "company_id": other_company.id})
            self.staff._open_house_assistant_chats()
            self.other_staff._open_house_assistant_chats()
            chat, other_chat = self._chat(self.staff), self._chat(self.other_staff)
            self._post(other_chat, self.other_staff, "A different question")
            self.authenticate(self.staff.login, self.staff.login)
            self._rpc("unavailable")
            self.assertFalse(self._notices(other_chat))
            self.assertFalse(self._notices(chat))

            self._post(chat, self.staff, "A question")
            self._post(chat, self.assistant, "Unrelated notice", "notification")
            self.assertTrue(self._rpc("waiting"))
            for lane, origin in (("prod", ORIGIN), ("preview-4", ORIGIN), ("", ORIGIN), ("preview", "https://invalid:99999")):
                with (
                    self.subTest(lane=lane, origin=origin),
                    patch.dict(os.environ, PLATFORM_INSTANCE=lane, LAUNCHPLANE_ORIGIN=origin),
                ):
                    self.assertFalse(self._rpc("waiting"))
                    self._rpc("unavailable")
                    self.assertFalse(self._notices(chat))
            self._rpc("unavailable")
            self._post(chat, self.staff, "A follow-up")
            self._rpc("unavailable")
            notice = self._notices(chat)
            self.assertEqual(len(notice), 1)
            self.assertEqual(notice.message_type, "notification")
            self.assertEqual(notice.author_id, self.assistant.partner_id)
            self.assertIn(NOTICE, notice.body)
            self.assertTrue(self._rpc("waiting"))

            self._post(chat, self.assistant, ANSWER)
            self.assertFalse(self._rpc("waiting"))
            self._rpc("unavailable")
            self.assertEqual(len(self._notices(chat)), 1)
            self._post(chat, self.staff, "A new question after the answer")
            self._rpc("unavailable")
            self.assertEqual(len(self._notices(chat)), 2)

    def test_only_web_sign_in_opens_welcome_on_a_configured_preview(self) -> None:
        user = self.staff
        self.authenticate(None, None)
        with patch.dict(os.environ, PLATFORM_INSTANCE="preview", LAUNCHPLANE_ORIGIN=ORIGIN):
            response = self.url_open(
                "/web/session/authenticate",
                json={"jsonrpc": "2.0", "params": {"db": self.env.cr.dbname, "login": user.login, "password": user.login}},
            ).json()
            self.assertEqual(response.get("result", {}).get("uid"), user.id)
            self.assertFalse(self._rpc("waiting"))
            self.assertFalse(self._chat(user))

            self.authenticate(None, None)
            login = self.url_open("/web/login")
            token = html.fromstring(login.content).xpath("//input[@name='csrf_token']/@value")[0]
            credentials = {"login": user.login, "password": user.login, "csrf_token": token, "redirect": "/odoo/apps"}
            login = self.url_open("/web/login", data=credentials, allow_redirects=False)
            self.assertEqual(login.headers.get("Location"), "/odoo/apps")
            self.assertFalse(self._chat(user))
            self.assertFalse(self._rpc("waiting"))
            chat = self._chat(user)
            self.assertEqual(len(chat.message_ids), 1)
            self.assertEqual(chat.message_ids.author_id, self.assistant.partner_id)
            self.assertFalse(self._rpc("waiting"))
            self.env.invalidate_all()
            self.assertEqual(len(chat.message_ids), 1)

    def test_browser_rings_for_saved_comments_and_retries_on_open(self) -> None:
        with patch.dict(os.environ, PLATFORM_INSTANCE="preview", LAUNCHPLANE_ORIGIN=ORIGIN):
            self.staff._open_house_assistant_chats()
            chat = self._chat(self.staff)
            with patch.dict(os.environ, LAUNCHPLANE_ORIGIN=""):
                self._post(chat, self.staff, "Is the sample order ready?")
            original_navigate = ChromeBrowser.navigate_to

            def install_launchplane(browser: ChromeBrowser, url: str, **kwargs: object) -> None:
                browser._websocket_request(
                    "Page.addScriptToEvaluateOnNewDocument",
                    params={
                        "source": f"""
                        window.rings = [];
                        const nativeFetch = window.fetch;
                        window.fetch = (url, options) => {{
                            if (String(url) !== {json.dumps(f"{ORIGIN}/house-assistant")}) {{
                                return nativeFetch(url, options);
                            }}
                            if (options.method !== "POST" || options.credentials !== "omit" ||
                                options.body !== undefined || options.headers !== undefined) {{
                                throw new Error("Incorrect ring request");
                            }}
                            window.rings.push(options.signal);
                            if (window.rings.length === 1) {{
                                return Promise.resolve(Response.json({{version: 1, listening: true}}));
                            }}
                            return new Promise((resolve, reject) => {{
                                options.signal.addEventListener("abort", () => reject(options.signal.reason));
                            }});
                        }};
                    """
                    },
                )
                original_navigate(browser, url, **kwargs)

            with patch.object(ChromeBrowser, "navigate_to", install_launchplane):
                self.browser_js(
                    "/odoo/apps",
                    f"""(async () => {{
                        const {{ rpc }} = odoo.loader.modules.get("@web/core/network/rpc");
                        const check = (condition, message) => {{
                            if (!condition) throw new Error(message);
                        }};
                        const waitFor = async (condition) => {{
                            for (let count = 0; count < 150; count++) {{
                                if (condition()) return;
                                await new Promise((resolve) => setTimeout(resolve, 100));
                            }}
                            throw new Error("Browser did not ring or display the notice");
                        }};
                        const services = odoo.__WOWL_DEBUG__.root.env.services;
                        const chat = await services["mail.store"]["discuss.channel"].getOrFetch({chat.id});
                        await chat.thread.openChatWindow({{ bypassCompact: true }});
                        await waitFor(() => window.rings.length === 1);
                        const post = (body, message_type) => rpc("/mail/message/post", {{
                            thread_model: "discuss.channel",
                            thread_id: {chat.id},
                            post_data: {{body, message_type, subtype_xmlid: "mail.mt_comment"}},
                        }});
                        await post("A notification", "notification");
                        check(window.rings.length === 1, "A notification rang");
                        const saved = await post("Could someone check the sample order?", "comment");
                        check(Boolean(saved.message_id), "The comment did not save");
                        await waitFor(() => window.rings.length === 2);
                        check(!window.rings[1].aborted, "The comment waited for Launchplane");
                        await waitFor(() => document.body.textContent.includes({json.dumps(NOTICE)}));
                        check(window.rings[1].aborted, "The unanswered ring was not aborted");
                        console.log("test successful");
                    }})();""",
                    ready="Boolean(odoo.__WOWL_DEBUG__?.root && document.querySelector('.o_main_navbar'))",
                    login=self.staff.login,
                )
            self.assertEqual(len(self._notices(chat)), 1)
