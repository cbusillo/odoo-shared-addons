from typing import Literal

from odoo import models


class Website(models.Model):
    _inherit = "website"

    def write(self, vals: "odoo.values.website") -> Literal[True]:
        if vals == {"auth_signup_uninvited": "b2c"} and self._installing_website_sale():
            return True
        return super().write(vals)

    def _installing_website_sale(self) -> bool:
        if self.env.registry.ready or not self.env.su:
            return False
        website_sale = self.env.ref("base.module_website_sale", raise_if_not_found=False)
        return bool(website_sale and website_sale.state == "to install" and website_sale.name in self.env.registry._init_modules)
