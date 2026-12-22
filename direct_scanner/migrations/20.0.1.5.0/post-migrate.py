from odoo import SUPERUSER_ID, api
from odoo.addons.direct_scanner.hooks import seed_base_firmware_minimum
from odoo.sql_db import Cursor


def migrate(cr: Cursor, _version: str) -> None:
    seed_base_firmware_minimum(api.Environment(cr, SUPERUSER_ID, {}))
