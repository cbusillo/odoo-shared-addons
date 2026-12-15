import random
import secrets
from datetime import datetime, timedelta

from odoo import Command
from odoo.api import Environment

from ..base_types import OdooValue
from ..test_helpers import generate_unique_name, generate_unique_sku


def _get_root_product_category(
    environment: Environment,
) -> "odoo.model.product_category":
    root_category = environment["product.category"].search([("parent_id", "=", False)], limit=1)
    if not root_category:
        root_category = environment["product.category"].create({"name": "All"})
    return root_category


class ProductFactory:
    @classmethod
    def create(cls, environment: Environment, **kwargs: OdooValue) -> "odoo.model.product_template":
        category_id = kwargs.get("categ_id") or _get_root_product_category(environment).id
        defaults = {
            "name": generate_unique_name("Test Product"),
            "default_code": generate_unique_sku(),
            "type": "consu",
            "list_price": 100.0,
            "standard_price": 50.0,
            "sale_ok": True,
            "purchase_ok": True,
            "categ_id": category_id,
            "uom_id": environment.ref("uom.product_uom_unit").id,
        }
        defaults.update(kwargs)
        return environment["product.template"].create(defaults)

    @classmethod
    def create_batch(cls, environment: Environment, count: int = 5, **kwargs: OdooValue) -> "odoo.model.product_template":
        product_ids: list[int] = []
        for _ in range(count):
            product_ids.append(cls.create(environment, **kwargs).id)
        return environment["product.template"].browse(product_ids)

    @classmethod
    def create_with_variants(
        cls,
        environment: Environment,
        variant_count: int = 3,
        **kwargs: OdooValue,
    ) -> "odoo.model.product_template":
        product_template = cls.create(environment, **kwargs)

        color_attribute = environment["product.attribute"].create(
            {
                "name": "Test Color",
                "create_variant": "always",
            }
        )

        color_names = ["Red", "Blue", "Green", "Yellow", "Black"][:variant_count]
        color_values = []
        for color_name in color_names:
            color_values.append(
                environment["product.attribute.value"].create(
                    {
                        "name": color_name,
                        "attribute_id": color_attribute.id,
                    }
                )
            )

        environment["product.template.attribute.line"].create(
            {
                "product_tmpl_id": product_template.id,
                "attribute_id": color_attribute.id,
                "value_ids": [(6, 0, [color_value.id for color_value in color_values])],
            }
        )

        return product_template


class PartnerFactory:
    @classmethod
    def create(cls, environment: Environment, **kwargs: OdooValue) -> "odoo.model.res_partner":
        timestamp = datetime.now().timestamp()
        defaults = {
            "name": generate_unique_name("Test Partner"),
            "email": f"test_{timestamp}@example.com",
            "is_company": False,
            "customer_rank": 1,
            "supplier_rank": 0,
            "street": "123 Test Street",
            "city": "Test City",
            "zip": "12345",
            "country_id": environment.ref("base.us").id,
            "phone": f"+1{random.randint(2000000000, 9999999999)}",
        }
        defaults.update(kwargs)
        return environment["res.partner"].create(defaults)

    @classmethod
    def create_company(cls, environment: Environment, **kwargs: OdooValue) -> "odoo.model.res_partner":
        kwargs["is_company"] = True
        if "name" not in kwargs:
            kwargs["name"] = generate_unique_name("Test Company")
        return cls.create(environment, **kwargs)

    @classmethod
    def create_with_contacts(
        cls,
        environment: Environment,
        contact_count: int = 2,
        **kwargs: OdooValue,
    ) -> tuple["odoo.model.res_partner", "odoo.model.res_partner"]:
        company_partner = cls.create_company(environment, **kwargs)

        contact_partners = environment["res.partner"].browse()
        for contact_index in range(contact_count):
            contact_partner = cls.create(
                environment,
                parent_id=company_partner.id,
                name=f"Contact {contact_index + 1}",
                type="contact",
            )
            contact_partners |= contact_partner

        return company_partner, contact_partners


class SaleOrderFactory:
    @staticmethod
    def create(environment: Environment, **kwargs: OdooValue) -> "odoo.model.sale_order":
        partner = kwargs.get("partner_id")
        if not partner:
            partner = PartnerFactory.create(environment)
            kwargs["partner_id"] = partner.id
        elif isinstance(partner, int):
            kwargs["partner_id"] = partner
        elif hasattr(partner, "id"):
            kwargs["partner_id"] = partner.id
        else:
            raise TypeError(f"Unsupported partner_id type for SaleOrderFactory: {type(partner)!r}")

        defaults = {
            "partner_id": kwargs["partner_id"],
            "date_order": datetime.now(),
            "validity_date": datetime.now() + timedelta(days=30),
            "pricelist_id": environment["product.pricelist"].search([], limit=1).id,
            "payment_term_id": environment.ref("account.account_payment_term_immediate").id,
            "user_id": environment.user.id,
            "team_id": environment["crm.team"].search([], limit=1).id,
        }
        defaults.update(kwargs)

        order_lines = defaults.pop("order_line", [])
        sale_order = environment["sale.order"].create(defaults)

        if not order_lines:
            order_lines = SaleOrderFactory._create_default_lines(environment, sale_order)

        for order_line_values in order_lines:
            if isinstance(order_line_values, dict):
                order_line_values["order_id"] = sale_order.id
                environment["sale.order.line"].create(order_line_values)

        return sale_order

    @staticmethod
    def _create_default_lines(
        environment: Environment,
        sale_order: "odoo.model.sale_order",
    ) -> list["odoo.values.sale_order_line"]:
        products = ProductFactory.create_batch(environment, count=2)
        order_lines = []

        for product_template in products:
            order_lines.append(
                {
                    "order_id": sale_order.id,
                    "product_id": product_template.product_variant_id.id,
                    "product_uom_qty": random.randint(1, 10),
                    "price_unit": product_template.list_price,
                }
            )

        return order_lines


class DeliveryCarrierFactory:
    @staticmethod
    def create(environment: Environment, **kwargs: OdooValue) -> "odoo.model.delivery_carrier":
        defaults = {
            "name": kwargs.get("name", generate_unique_name("Test Carrier")),
            "delivery_type": kwargs.get("delivery_type", "fixed"),
            "product_id": kwargs.get("product_id") or environment.ref("delivery.product_product_delivery").id,
            "fixed_price": kwargs.get("fixed_price", 10.0),
        }
        defaults.update(kwargs)
        return environment["delivery.carrier"].create(defaults)


class ProductTagFactory:
    @staticmethod
    def create(environment: Environment, **kwargs: OdooValue) -> "odoo.model.product_tag":
        defaults = {
            "name": generate_unique_name("Test Tag"),
            "sequence": kwargs.get("sequence", 10),
            "color": kwargs.get("color", random.randint(1, 11)),
        }
        defaults.update(kwargs)
        return environment["product.tag"].create(defaults)


class CrmTagFactory:
    @staticmethod
    def create(environment: Environment, **kwargs: OdooValue) -> "odoo.model.crm_tag":
        defaults = {
            "name": generate_unique_name("Test CRM Tag"),
            "color": kwargs.get("color", random.randint(1, 11)),
        }
        defaults.update(kwargs)
        return environment["crm.tag"].create(defaults)


class SaleOrderLineFactory:
    @staticmethod
    def create(environment: Environment, **kwargs: OdooValue) -> "odoo.model.sale_order_line":
        order_id = kwargs.get("order_id")
        if not order_id:
            sale_order = SaleOrderFactory.create(environment)
            order_id = sale_order.id

        product_id = kwargs.get("product_id")
        if not product_id:
            product_template = ProductFactory.create(environment)
            product_id = product_template.product_variant_id.id

        defaults = {
            "order_id": order_id,
            "product_id": product_id,
            "product_uom_qty": kwargs.get("product_uom_qty", random.randint(1, 10)),
            "price_unit": kwargs.get("price_unit", 100.0),
        }
        defaults.update(kwargs)
        return environment["sale.order.line"].create(defaults)


class ProductAttributeFactory:
    @staticmethod
    def create(environment: Environment, **kwargs: OdooValue) -> "odoo.model.product_attribute":
        defaults = {
            "name": generate_unique_name("Test Attribute"),
            "create_variant": kwargs.get("create_variant", "always"),
            "display_type": kwargs.get("display_type", "radio"),
            "sequence": kwargs.get("sequence", 10),
        }
        defaults.update(kwargs)
        return environment["product.attribute"].create(defaults)

    @staticmethod
    def create_with_values(
        environment: Environment,
        value_count: int = 3,
        **kwargs: OdooValue,
    ) -> tuple["odoo.model.product_attribute", "odoo.model.product_attribute_value"]:
        attribute = ProductAttributeFactory.create(environment, **kwargs)

        attribute_values = environment["product.attribute.value"].browse()
        for value_index in range(value_count):
            attribute_value = environment["product.attribute.value"].create(
                {
                    "name": f"Value {value_index + 1}",
                    "attribute_id": attribute.id,
                    "sequence": 10 + value_index,
                }
            )
            attribute_values |= attribute_value

        return attribute, attribute_values


class ResUsersFactory:
    @staticmethod
    def create(environment: Environment, **kwargs: OdooValue) -> "odoo.model.res_users":
        timestamp = datetime.now().timestamp()
        defaults = {
            "name": generate_unique_name("Test User"),
            "login": f"test_user_{timestamp}_{secrets.token_hex(4)}",
            "password": secrets.token_urlsafe(32),
            "email": f"test_{timestamp}@example.com",
            "group_ids": [(6, 0, [environment.ref("base.group_user").id])],
        }
        defaults.update(kwargs)
        return environment["res.users"].create(defaults)


class CurrencyFactory:
    @staticmethod
    def create(environment: Environment, **kwargs: OdooValue) -> "odoo.model.res_currency":
        defaults = {
            "name": kwargs.get("name", f"TST{random.randint(100, 999)}"),
            "symbol": kwargs.get("symbol", "$"),
            "rate": kwargs.get("rate", 1.0),
            "position": kwargs.get("position", "before"),
            "rounding": kwargs.get("rounding", 0.01),
        }
        defaults.update(kwargs)
        return environment["res.currency"].create(defaults)


class FiscalPositionFactory:
    @staticmethod
    def create(environment: Environment, **kwargs: OdooValue) -> "odoo.model.account_fiscal_position":
        defaults = {
            "name": generate_unique_name("Test Fiscal Position"),
            "sequence": kwargs.get("sequence", 10),
        }
        defaults.update(kwargs)
        return environment["account.fiscal.position"].create(defaults)


def _company_warehouse(environment: Environment) -> "odoo.model.stock_warehouse":
    return environment["stock.warehouse"].search([("company_id", "=", environment.company.id)], limit=1)


def _storable_product(environment: Environment) -> "odoo.model.product_product":
    return ProductFactory.create(environment, is_storable=True).product_variant_id


class VendorFactory:
    @staticmethod
    def create(
        environment: Environment,
        *,
        supplies: "odoo.model.product_product | None" = None,
        price: float = 10.0,
        **kwargs: OdooValue,
    ) -> "odoo.model.res_partner":
        vendor_values = {"name": generate_unique_name("Test Vendor"), "customer_rank": 0, "supplier_rank": 1}
        vendor_values.update(kwargs)
        vendor = PartnerFactory.create_company(environment, **vendor_values)
        if supplies:
            environment["product.supplierinfo"].create(
                [
                    {
                        "partner_id": vendor.id,
                        "product_tmpl_id": product.product_tmpl_id.id,
                        "product_id": product.id,
                        "price": price,
                    }
                    for product in supplies
                ]
            )
        return vendor


class PickingFactory:
    @staticmethod
    def create(
        environment: Environment,
        *,
        picking_type: "odoo.model.stock_picking_type | None" = None,
        product: "odoo.model.product_product | None" = None,
        quantity: float = 1.0,
        confirm: bool = True,
        **kwargs: OdooValue,
    ) -> "odoo.model.stock_picking":
        product = product or _storable_product(environment)
        values = {
            "picking_type_id": (picking_type or _company_warehouse(environment).out_type_id).id,
            "move_ids": [Command.create({"product_id": product.id, "product_uom_qty": quantity})],
        }
        values.update(kwargs)
        picking = environment["stock.picking"].create(values)
        if confirm:
            picking.action_confirm()
        return picking

    @staticmethod
    def validate(picking: "odoo.model.stock_picking") -> None:
        if picking.state == "draft":
            picking.action_confirm()
        if picking.state != "assigned":
            picking.action_assign()
        _refuse_short_moves(picking)
        _open_moves(picking).picked = True
        result = picking.button_validate()
        if picking.state != "done":
            follow_up = result.get("res_model") if isinstance(result, dict) else result
            raise AssertionError(f"{picking.display_name} stopped in state {picking.state!r}; Validate returned {follow_up!r}")


def _open_moves(picking: "odoo.model.stock_picking") -> "odoo.model.stock_move":
    return picking.move_ids.filtered(lambda move: move.state not in ("done", "cancel"))


def _refuse_short_moves(picking: "odoo.model.stock_picking") -> None:
    for move in _open_moves(picking):
        if move.uom_id.compare(move.quantity, move.product_uom_qty) < 0:
            raise AssertionError(
                f"{picking.display_name} has {move.quantity} of {move.product_uom_qty} {move.product_id.display_name} ready"
            )


class PurchaseOrderFactory:
    @staticmethod
    def create(
        environment: Environment,
        *,
        product: "odoo.model.product_product | None" = None,
        quantity: float = 1.0,
        vendor: "odoo.model.res_partner | None" = None,
        price_unit: float | None = None,
        confirm: bool = True,
        **kwargs: OdooValue,
    ) -> "odoo.model.purchase_order":
        product = product or _storable_product(environment)
        vendor = vendor or VendorFactory.create(environment, supplies=product)
        line_values = {"product_id": product.id, "product_qty": quantity}
        if price_unit is not None:
            line_values["price_unit"] = price_unit
        values = {
            "partner_id": vendor.id,
            "picking_type_id": _company_warehouse(environment).in_type_id.id,
            "order_line": [Command.create(line_values)],
        }
        values.update(kwargs)
        order = environment["purchase.order"].create(values)
        if confirm:
            order.button_confirm()
            if order.state != "purchase":
                raise AssertionError(f"{order.display_name} stopped in state {order.state!r} after Confirm Order")
        return order

    @staticmethod
    def receive(order: "odoo.model.purchase_order") -> "odoo.model.stock_picking":
        receipts = order.picking_ids.filtered(
            lambda picking: picking.picking_type_code == "incoming" and picking.state not in ("done", "cancel")
        )
        if not receipts:
            raise AssertionError(f"{order.display_name} in state {order.state!r} has no open receipt to receive")
        for receipt in receipts:
            PickingFactory.validate(receipt)
        return receipts


class StockQuantFactory:
    @staticmethod
    def create(
        environment: Environment,
        *,
        product: "odoo.model.product_product | None" = None,
        quantity: float = 10.0,
        location: "odoo.model.stock_location | None" = None,
        lot: "odoo.model.stock_lot | None" = None,
    ) -> "odoo.model.stock_quant":
        values = {
            "product_id": (product or _storable_product(environment)).id,
            "location_id": (location or _company_warehouse(environment).lot_stock_id).id,
            "inventory_quantity": quantity,
        }
        if lot:
            values["lot_id"] = lot.id
        quant = environment["stock.quant"].with_context(inventory_mode=True).create(values)
        conflict = quant.action_apply_inventory()
        if conflict:
            raise AssertionError(f"Inventory count for {quant.display_name} opened {conflict['res_model']!r}")
        return quant


__all__ = [
    "CrmTagFactory",
    "CurrencyFactory",
    "DeliveryCarrierFactory",
    "FiscalPositionFactory",
    "PartnerFactory",
    "PickingFactory",
    "ProductAttributeFactory",
    "ProductFactory",
    "ProductTagFactory",
    "PurchaseOrderFactory",
    "ResUsersFactory",
    "SaleOrderFactory",
    "SaleOrderLineFactory",
    "StockQuantFactory",
    "VendorFactory",
]
