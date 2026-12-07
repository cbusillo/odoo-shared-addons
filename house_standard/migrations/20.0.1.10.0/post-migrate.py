import logging

from odoo import SUPERUSER_ID, api
from odoo.sql_db import Cursor

_logger = logging.getLogger(__name__)


def migrate(cr: Cursor, version: str) -> None:
    env = api.Environment(cr, SUPERUSER_ID, {})
    generated = env["res.partner"].with_context(active_test=False).search([])._with_generated_avatar()
    generated._store_generated_avatar()
    _logger.info("Redrew %s generated avatar(s) with first and last initials", len(generated))
