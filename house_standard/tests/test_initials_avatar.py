import base64
import io

from odoo import Command
from odoo.addons.base.models.avatar_mixin import AvatarMixin
from odoo.tests import TransactionCase, tagged
from PIL import Image

OLDER_ODOO_AVATAR = (
    "<?xml version='1.0' encoding='UTF-8' ?>"
    "<svg height='180' width='180' xmlns='http://www.w3.org/2000/svg' xmlns:xlink='http://www.w3.org/1999/xlink'>"
    "<rect fill='hsl(250, 69%, 45%)' height='180' width='180'/>"
    "<text fill='#ffffff' font-size='96' text-anchor='middle' x='90' y='125' font-family='sans-serif'>A</text>"
    "</svg>"
)


def png_photo() -> str:
    buffer = io.BytesIO()
    Image.new("RGB", (4, 4), (200, 30, 30)).save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode()


@tagged("-at_install", "post_install")
class TestInitialsAvatar(TransactionCase):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.internal_group = cls.env.ref("base.group_user")

    def _create_staff(self, name: str, login: str) -> "odoo.model.res_users":
        return self.env["res.users"].create({"name": name, "login": login, "group_ids": [Command.set([self.internal_group.id])]})

    def assertAvatarShows(self, partner: "odoo.model.res_partner", initials: str) -> None:
        content = partner.image_1920.content
        self.assertIn(f">{initials}</text>".encode(), content, content)

    def test_new_user_avatar_shows_first_and_last_initials(self) -> None:
        user = self._create_staff("Jon Smith", "initials-new")
        self.assertAvatarShows(user.partner_id, "JS")
        self.assertAvatarShows(self._create_staff("Cher", "initials-single"), "C")

    def test_copied_user_gets_own_initials(self) -> None:
        original = self._create_staff("Al Jones", "initials-original")
        named_copy = original.copy({"name": "Jon Smith", "login": "initials-named-copy"})
        self.assertAvatarShows(named_copy.partner_id, "JS")

        plain_copy = original.copy({"login": "initials-plain-copy"})
        plain_copy.name = "Jon Smith"
        self.assertAvatarShows(plain_copy.partner_id, "JS")
        self.assertAvatarShows(original.partner_id, "AJ")

    def test_staff_renaming_themselves_keeps_an_svg_avatar(self) -> None:
        user = self._create_staff("Al Jones", "initials-self-rename")
        user.with_user(user).write({"name": "Jane Doe"})
        self.assertAvatarShows(user.partner_id, "JD")
        attachment = self.env["ir.attachment"].search(
            [("res_model", "=", "res.partner"), ("res_field", "=", "image_1920"), ("res_id", "=", user.partner_id.id)]
        )
        self.assertEqual(attachment.mimetype, "image/svg+xml")

    def test_uploaded_photo_is_kept_and_copy_gets_own_initials(self) -> None:
        user = self._create_staff("Al Jones", "initials-photo")
        user.image_1920 = png_photo()
        photo = user.image_1920.content

        user.name = "Jon Smith"
        photo_copy = user.copy({"name": "Jane Doe", "login": "initials-photo-copy"})

        self.assertEqual(user.image_1920.content, photo)
        self.assertAvatarShows(photo_copy.partner_id, "JD")

    def test_install_and_upgrade_redraw_only_generated_avatars(self) -> None:
        partners = self.env["res.partner"]
        earlier_avatar = partners.create({"name": "Jon Smith"})
        earlier_avatar.image_1920 = AvatarMixin._avatar_generate_svg(earlier_avatar)
        self.assertAvatarShows(earlier_avatar, "J")
        older_odoo_avatar = partners.create({"name": "Al Jones"})
        older_odoo_avatar.image_1920 = base64.b64encode(OLDER_ODOO_AVATAR.encode()).decode()
        self.assertAvatarShows(older_odoo_avatar, "A")
        photo = partners.create({"name": "Jane Doe", "image_1920": png_photo()})
        photo_content = photo.image_1920.content

        self.env["res.partner"]._redraw_all_generated_avatars()

        self.assertAvatarShows(earlier_avatar, "JS")
        self.assertAvatarShows(older_odoo_avatar, "AJ")
        self.assertEqual(photo.image_1920.content, photo_content)
