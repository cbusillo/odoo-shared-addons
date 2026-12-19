from io import BytesIO

from odoo import http
from odoo.addons.environment_banner.models.ir_http import PWA_ICON_PATH
from odoo.addons.web.controllers.webmanifest import WebManifest
from odoo.http import request
from PIL import Image, ImageOps

MASKABLE_LOGO_SCALE = 0.56
INVALID_LOGO_ERRORS = (OSError, Image.DecompressionBombError)


def render_pwa_icon(logo: bytes, size: int) -> bytes:
    with Image.open(BytesIO(logo)) as source:
        safe_size = round(size * MASKABLE_LOGO_SCALE)
        logo_image = ImageOps.contain(ImageOps.exif_transpose(source).convert("RGBA"), (safe_size, safe_size))
    icon = Image.new("RGB", (size, size), "white")
    offset = ((size - logo_image.width) // 2, (size - logo_image.height) // 2)
    icon.paste(logo_image, offset, logo_image)
    with BytesIO() as output:
        icon.save(output, format="PNG")
        return output.getvalue()


class EnvironmentWebManifest(WebManifest):
    def _get_webmanifest(self) -> dict:
        manifest = super()._get_webmanifest()
        ir_http = request.env["ir.http"]
        manifest["name"] = ir_http._pwa_name(manifest["name"])
        if ir_http._pwa_has_company_icon():
            for icon in manifest["icons"]:
                size = icon["sizes"]
                if size in ("192x192", "512x512"):
                    icon["src"] = f"{PWA_ICON_PATH}/{size.partition('x')[0]}"
                    icon["purpose"] = "any maskable"
        return manifest

    @http.route(f"{PWA_ICON_PATH}/<int:size>", type="http", auth="public", methods=["GET"], readonly=True)
    def pwa_company_icon(self, size: int) -> http.Response:
        if size not in (180, 192, 512):
            raise request.not_found()
        ir_http = request.env["ir.http"]
        if ir_http._pwa_has_company_icon():
            try:
                icon = render_pwa_icon(ir_http._pwa_company().logo.content, size)
            except INVALID_LOGO_ERRORS:
                return request.redirect(f"/{self._icon_path()}", code=302)
            return http.Response(icon, content_type="image/png", headers={"Cache-Control": "no-cache"})
        return request.redirect(f"/{self._icon_path()}", code=302)
