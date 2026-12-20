from typing import Final

from odoo.addons.external_ids.models.external_reference import ExternalIdBinding

EBAY_SYSTEM_CODE: Final = "ebay"
EBAY_ORDER_BINDING: Final = ExternalIdBinding(system_code=EBAY_SYSTEM_CODE, resource_name="order")
EBAY_ORDER_LINE_BINDING: Final = ExternalIdBinding(system_code=EBAY_SYSTEM_CODE, resource_name="order_line")
EBAY_LISTING_BINDING: Final = ExternalIdBinding(system_code=EBAY_SYSTEM_CODE, resource_name="listing")
