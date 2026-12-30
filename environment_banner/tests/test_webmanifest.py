import os
from io import BytesIO
from unittest.mock import patch

from lxml import html
from odoo.addons.environment_banner.controllers.webmanifest import render_pwa_icon
from odoo.tests import HttpCase, tagged
from odoo.tools import BinaryBytes
from PIL import Image, ImageChops, ImageDraw


@tagged("-at_install", "post_install")
class TestEnvironmentWebManifest(HttpCase):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.company = cls.env["res.company"]._get_main_company()
        cls.company.name = "Example Repairs"
        with BytesIO() as logo:
            Image.new("RGB", (300, 180), "navy").save(logo, format="PNG")
            cls.company.logo = BinaryBytes(logo.getvalue())
        cls.env["ir.config_parameter"].set_str("web.web_app_name", "Copied production setting")

    def test_production_manifest_and_safari_serve_padded_company_logo(self) -> None:
        self.authenticate("admin", "admin")
        with patch.dict(os.environ, {"PLATFORM_INSTANCE": "prod"}):
            manifest_response = self.url_open("/web/manifest.webmanifest")
            manifest_response.raise_for_status()
            manifest = manifest_response.json()
            self.assertEqual(manifest["name"], self.company.name)
            sizes = {icon["sizes"] for icon in manifest["icons"]}
            self.assertEqual(sizes, {"192x192", "512x512"})
            for icon in manifest["icons"]:
                self.assertIn("maskable", icon["purpose"].split())
                self._assert_company_icon(icon["src"], int(icon["sizes"].partition("x")[0]))
            self._assert_company_icon(self._apple_touch_icon(), 180)

    def test_testing_manifest_uses_lane_name_and_odoo_artwork_with_copied_logo(self) -> None:
        self.authenticate("admin", "admin")
        with patch.dict(os.environ, {"PLATFORM_INSTANCE": "testing"}):
            manifest = self.url_open("/web/manifest.webmanifest").json()
            self.assertEqual(manifest["name"], f"{self.company.name} Testing")
            self._assert_odoo_icons(manifest)
            self.assertEqual(self._apple_touch_icon(), "/web/static/img/odoo-icon-ios.png")

    def test_production_without_logo_uses_odoo_artwork(self) -> None:
        self.company.logo = False
        self.authenticate("admin", "admin")
        with patch.dict(os.environ, {"PLATFORM_INSTANCE": "prod"}):
            manifest = self.url_open("/web/manifest.webmanifest").json()
            self.assertEqual(manifest["name"], self.company.name)
            self._assert_odoo_icons(manifest)
            self.assertEqual(self._apple_touch_icon(), "/web/static/img/odoo-icon-ios.png")

    def test_default_logo_keeps_the_products_own_touch_icon(self) -> None:
        self.company.logo = False
        view = self.env["ir.ui.view"].create(
            {
                "name": "Product touch icon",
                "type": "qweb",
                "inherit_id": self.env.ref("web.webclient_bootstrap").id,
                "arch": """<xpath expr="//link[@rel='apple-touch-icon']" position="attributes">
                    <attribute name="href">/product/icon.png</attribute>
                </xpath>""",
            }
        )
        self.authenticate("admin", "admin")
        for priority in (1, 99):
            view.priority = priority
            with self.subTest(priority=priority), patch.dict(os.environ, {"PLATFORM_INSTANCE": "prod"}):
                self.assertEqual(self._apple_touch_icon(), "/product/icon.png")

    def test_empty_space_around_a_round_logo_does_not_shrink_it(self) -> None:
        logo = Image.new("RGBA", (400, 300))
        ImageDraw.Draw(logo).ellipse((150, 100, 249, 199), fill="navy")
        with BytesIO() as output:
            logo.save(output, format="PNG")
            content = output.getvalue()
        with Image.open(BytesIO(render_pwa_icon(content, 500))) as icon:
            left, top, right, bottom = ImageChops.invert(icon).getbbox() or (0, 0, 0, 0)
        self.assertAlmostEqual(right - left, 400, delta=12)
        self.assertAlmostEqual(bottom - top, 400, delta=12)
        self.assertGreaterEqual(min(left, top, 500 - right, 500 - bottom), 49)

    def _apple_touch_icon(self) -> str:
        response = self.url_open("/odoo")
        response.raise_for_status()
        return html.fromstring(response.content).xpath("//link[@rel='apple-touch-icon']/@href")[0]

    def _assert_odoo_icons(self, manifest: dict) -> None:
        self.assertEqual(
            {icon["src"] for icon in manifest["icons"]},
            {"/web/static/img/odoo-icon-192x192.png", "/web/static/img/odoo-icon-512x512.png"},
        )

    def _assert_company_icon(self, url: str, size: int) -> None:
        response = self.url_open(url)
        response.raise_for_status()
        self.assertEqual(response.headers["Content-Type"], "image/png")
        with Image.open(BytesIO(response.content)) as icon:
            self.assertEqual(icon.size, (size, size))
            self.assertEqual(icon.getpixel((size // 2, size // 2)), (0, 0, 128))
            self.assertEqual(icon.getpixel((size // 8, size // 2)), (255, 255, 255))
