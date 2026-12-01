from odoo import api, fields, models


class ResUsers(models.Model):
    _inherit = "res.users"

    backend_color_scheme = fields.Selection(
        [("light", "Light"), ("dark", "Dark"), ("device", "Follow the device")],
        string="Appearance",
        compute="_compute_backend_color_scheme",
        inverse="_inverse_backend_color_scheme",
        user_writeable=True,
        required=True,
    )

    @api.depends("dark_mode", "dark_mode_device_dependent")
    def _compute_backend_color_scheme(self) -> None:
        for user in self:
            user.backend_color_scheme = "device" if user.dark_mode_device_dependent else ("dark" if user.dark_mode else "light")

    def _inverse_backend_color_scheme(self) -> None:
        for user in self:
            scheme = user.backend_color_scheme
            user.write({"dark_mode": scheme == "dark", "dark_mode_device_dependent": scheme == "device"})
