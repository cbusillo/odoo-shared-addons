import logging

from odoo import SUPERUSER_ID, api
from odoo.sql_db import Cursor

_logger = logging.getLogger(__name__)


def migrate(cr: Cursor, version: str) -> None:
    env = api.Environment(cr, SUPERUSER_ID, {})
    redrawn = env["res.partner"]._redraw_all_generated_avatars()
    _logger.info("Redrew %s generated avatar(s) with first and last initials", redrawn)
