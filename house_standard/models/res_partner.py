import re

from odoo import SUPERUSER_ID, api, fields, models
from odoo.addons.base.models.avatar_mixin import generate_text_avatar_svg
from odoo.addons.mail.models.discuss.discuss_channel import avatar_initials
from odoo.tools import BinaryBytes, BinaryValue

GENERATED_AVATAR_MAX_BYTES = 2048
GENERATED_AVATAR = re.compile(
    rb"<\?xml version=.1\.0. encoding=.UTF-8. \?>"
    rb"<svg height=.180. width=.180. [^>]*>"
    rb"<rect fill=.(?:#[0-9A-Fa-f]{6}|hsl\(\d{1,3}, \d{1,3}%, \d{1,3}%\)). height=.180. width=.180./>"
    rb"<text [^>]*>[^<]{0,16}</text>"
    rb"</svg>"
)


def is_generated_avatar(image: BinaryValue) -> bool:
    return bool(image) and GENERATED_AVATAR.fullmatch(image.content) is not None


class ResPartner(models.Model):
    _inherit = "res.partner"

    def _avatar_generate_svg(self) -> BinaryBytes:
        name = self[self._avatar_name_field]
        created = self.create_date.timestamp() if self.create_date else ""
        return generate_text_avatar_svg(avatar_initials(name), f"{name}{created}")

    def write(self, vals: "odoo.values.res_partner") -> bool:
        if "name" not in vals or "image_1920" in vals:
            return super().write(vals)
        generated = self._with_generated_avatar()
        result = super().write(vals)
        generated._store_generated_avatar()
        return result

    def _with_generated_avatar(self) -> "odoo.model.res_partner":
        return self._generated_avatar_partners(fields.Domain("res_id", "in", self.ids))

    @api.model
    def _redraw_all_generated_avatars(self) -> int:
        generated = self._generated_avatar_partners(fields.Domain.TRUE)
        generated._store_generated_avatar()
        return len(generated)

    @api.model
    def _generated_avatar_partners(self, scope: fields.Domain) -> "odoo.model.res_partner":
        small_images = fields.Domain(
            [
                ("res_model", "=", "res.partner"),
                ("res_field", "=", "image_1920"),
                ("file_size", "<=", GENERATED_AVATAR_MAX_BYTES),
            ]
        )
        attachments = self.env["ir.attachment"].sudo().search(small_images & scope)
        candidates = self.browse(attachments.mapped("res_id")).exists()
        return candidates.filtered(lambda partner: is_generated_avatar(partner.sudo().image_1920))

    def _store_generated_avatar(self) -> None:
        for partner in self.with_user(SUPERUSER_ID):
            partner.image_1920 = partner._avatar_generate_svg()
