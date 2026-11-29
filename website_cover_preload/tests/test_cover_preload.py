import json
from html import escape

from lxml import html
from odoo.tests import HttpCase, tagged


@tagged("post_install", "-at_install")
class TestCoverPreload(HttpCase):
    def _create_page(self, content: str, name: str = "cover") -> str:
        url = f"/cover-preload-fixture-{name}"
        view = self.env["ir.ui.view"].create(
            {
                "name": "Cover preload fixture",
                "type": "qweb",
                "key": f"website_cover_preload.fixture_{name}",
                "arch": f'<t t-call="website.layout"><div id="wrap" class="oe_structure">{content}</div></t>',
            }
        )
        self.env["website.page"].create({"view_id": view.id, "url": url, "is_published": True})
        return url

    def _get_page(self, url: str) -> html.HtmlElement:
        response = self.url_open(url)
        self.assertEqual(response.status_code, 200)
        return html.fromstring(response.content)

    def test_new_native_cover_preloads_its_rendered_background(self) -> None:
        page = self._get_page(self._create_page('<t t-call="website.s_cover"/>'))
        (background,) = page.xpath('//section[contains(@class,"s_cover")]//span[contains(@class,"oe_img_bg")]')
        (preload,) = page.xpath('//head/link[@rel="preload" and @as="image"]')
        self.assertEqual(preload.get("fetchpriority"), "high")
        inline_url = background.get("style").split("url(", 1)[1].split(");", 1)[0].strip().strip("'\"")
        self.assertEqual(preload.get("href"), inline_url)

    def test_saved_cover_downloads_once_on_mobile_and_desktop(self) -> None:
        image_url = "/web/image/website.landscape_xl_1?width=480&height=320&unique=saved(cover)"
        page_url = self._create_page(
            '<section data-snippet="s_cover" class="s_cover oe_img_bg pt96 pb96 d-print-none" '
            f"style=\"background-image: url('{escape(image_url)}');\">"
            '<div class="container"><h1>Saved cover</h1></div></section>'
        )
        for viewport in ("412x823", "1366x768"):
            with self.subTest(viewport=viewport):
                self.browser_size = viewport
                self.browser_js(
                    page_url,
                    f"""
                    const expected = new URL({json.dumps(image_url)}, location.href).href;
                    if (window.innerWidth !== {int(viewport.split("x")[0])}) {{
                        throw Error("Unexpected cover test viewport");
                    }}
                    const preloads = document.querySelectorAll('head link[rel="preload"][as="image"]');
                    const cover = document.querySelector('#wrap > .s_cover');
                    if (preloads.length !== 1 || preloads[0].href !== expected || preloads[0].fetchPriority !== "high") {{
                        throw Error("Expected one high priority preload for the saved cover");
                    }}
                    if (!getComputedStyle(cover).backgroundImage.includes(expected) || !cover.getBoundingClientRect().height) {{
                        throw Error("Expected the visible cover to use the preloaded URL");
                    }}
                    const requests = performance.getEntriesByName(expected, "resource");
                    if (requests.length !== 1 || !requests[0].encodedBodySize || requests[0].initiatorType !== "link") {{
                        throw Error("Expected one downloaded cover image, initiated by the preload");
                    }}
                    console.log("test successful");
                    """,
                    ready="document.readyState === 'complete'",
                )

    def test_no_preload_without_a_first_visible_cover(self) -> None:
        for name, body in (
            ("plain", "<section><h1>Plain page</h1></section>"),
            ("lower", '<section style="height: 200vh;"><h1>Intro</h1></section><t t-call="website.s_cover"/>'),
            (
                "mobile-only",
                '<section class="s_cover d-lg-none" style="background-image: url(\'/web/image/website.landscape_xl_1\');"/>',
            ),
            (
                "editor-hidden",
                '<section class="s_cover" data-invisible="1" '
                "style=\"background-image: url('/web/image/website.landscape_xl_1');\"/>",
            ),
            (
                "conditional",
                '<section class="s_cover o_conditional_hidden" data-visibility="conditional" '
                "style=\"background-image: url('/web/image/website.landscape_xl_1');\"/>",
            ),
            (
                "ambiguous",
                '<section class="s_cover" style="background-image: url(/web/image/website.landscape_xl_1);">'
                '<span class="s_parallax_bg" style="background-image: url(/web/image/website.landscape_xl_2);"/>'
                "</section>",
            ),
        ):
            with self.subTest(name=name):
                page = self._get_page(self._create_page(body, name))
                self.assertFalse(page.xpath('//head/link[@rel="preload" and @as="image"]'))

    def test_editor_keeps_cover_without_preload(self) -> None:
        url = self._create_page('<t t-call="website.s_cover"/>')
        self.assertTrue(self._get_page(url).xpath('//head/link[@rel="preload" and @as="image"]'))
        self.authenticate("admin", "admin")
        page = self._get_page(f"{url}?enable_editor=1")
        self.assertEqual(page.get("data-editable"), "1")
        self.assertTrue(page.xpath('//section[contains(@class,"s_cover")]'))
        self.assertFalse(page.xpath('//head/link[@rel="preload" and @as="image"]'))
