from odoo import Command

from .common_imports import common
from .fixtures.factories import (
    PickingFactory,
    ProductFactory,
    PurchaseOrderFactory,
    StockQuantFactory,
    VendorFactory,
)


@common.tagged(*common.UNIT_TAGS)
class TestStockFactories(common.TransactionCase):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.warehouse = cls.env["stock.warehouse"].search([("company_id", "=", cls.env.company.id)], limit=1)
        cls.part = ProductFactory.create(cls.env, is_storable=True).product_variant_id

    def _on_hand(self, location: "odoo.model.stock_location | None" = None) -> float:
        return self.part.with_context(location=(location or self.warehouse.lot_stock_id).id).qty_available

    def test_vendor_without_vendor_price_breaks_purchase_pricing(self) -> None:
        vendor = VendorFactory.create(self.env, supplies=self.part, price=7.5)

        self.assertEqual(vendor.supplier_rank, 1)
        self.assertEqual(self.part.seller_ids.mapped(lambda seller: (seller.partner_id, seller.price)), [(vendor, 7.5)])

    def test_vendor_price_leaks_to_sibling_variants(self) -> None:
        supplied, sibling = ProductFactory.create_with_variants(self.env, variant_count=2, is_storable=True).product_variant_ids
        vendor = VendorFactory.create(self.env, supplies=supplied, price=7.5)

        prices = [
            PurchaseOrderFactory.create(self.env, product=variant, vendor=vendor).order_line.price_unit
            for variant in (supplied, sibling)
        ]

        self.assertEqual(prices[0], 7.5)
        self.assertNotEqual(prices[1], 7.5)

    def test_purchase_order_not_confirmed_into_receipt(self) -> None:
        order = PurchaseOrderFactory.create(self.env, product=self.part, quantity=4)

        self.assertEqual(order.state, "purchase")
        receipt = order.picking_ids
        self.assertEqual(receipt.picking_type_id.code, "incoming")
        self.assertEqual(receipt.move_ids.mapped(lambda move: (move.product_id, move.product_uom_qty)), [(self.part, 4)])

    def test_purchase_price_not_taken_from_vendor_price(self) -> None:
        vendor = VendorFactory.create(self.env, supplies=self.part, price=7.5)

        order = PurchaseOrderFactory.create(self.env, product=self.part, vendor=vendor)

        self.assertEqual(order.order_line.price_unit, 7.5)

    def test_receiving_purchase_order_leaves_stock_unchanged(self) -> None:
        order = PurchaseOrderFactory.create(self.env, product=self.part, quantity=4)

        receipts = PurchaseOrderFactory.receive(order)

        self.assertEqual(receipts.mapped("state"), ["done"])
        self.assertEqual(order.order_line.qty_received, 4)
        self.assertEqual(self._on_hand(), 4)

    def test_receiving_order_without_receipt_passes_silently(self) -> None:
        order = PurchaseOrderFactory.create(self.env, product=self.part, confirm=False)

        with self.assertRaisesRegex(AssertionError, "no open receipt"):
            PurchaseOrderFactory.receive(order)

    def test_receiving_validates_open_vendor_return(self) -> None:
        order = PurchaseOrderFactory.create(self.env, product=self.part, quantity=4)
        receipt = PurchaseOrderFactory.receive(order)
        vendor_return = receipt.browse(receipt.action_return()["res_id"])

        with self.assertRaisesRegex(AssertionError, "no open receipt"):
            PurchaseOrderFactory.receive(order)

        self.assertNotEqual(vendor_return.state, "done")
        self.assertEqual(self._on_hand(), 4)

    def test_defaults_receive_and_count_in_different_warehouses(self) -> None:
        first_warehouse = self.env["stock.warehouse"].create({"name": "Factory first", "code": "FFW", "sequence": 0})

        order = PurchaseOrderFactory.create(self.env)
        PurchaseOrderFactory.receive(order)
        product = order.order_line.product_id
        quant = StockQuantFactory.create(self.env, product=product, quantity=5)

        self.assertEqual(order.picking_ids.location_dest_id, first_warehouse.lot_stock_id)
        self.assertEqual(quant.location_id, first_warehouse.lot_stock_id)
        self.assertEqual(PickingFactory.create(self.env, product=product).picking_type_id, first_warehouse.out_type_id)

    def test_quant_written_without_inventory_count(self) -> None:
        shelf = self.env["stock.location"].create({"name": "Factory shelf", "location_id": self.warehouse.lot_stock_id.id})

        quant = StockQuantFactory.create(self.env, product=self.part, quantity=6, location=shelf)

        self.assertEqual((quant.location_id, quant.quantity), (shelf, 6))
        self.assertEqual(self._on_hand(shelf), 6)
        count_move = self.env["stock.move"].search([("product_id", "=", self.part.id), ("location_dest_id", "=", shelf.id)])
        self.assertEqual(count_move.mapped(lambda move: (move.state, move.is_inventory)), [("done", True)])

    def test_recount_adds_instead_of_setting_on_hand(self) -> None:
        StockQuantFactory.create(self.env, product=self.part, quantity=6)

        StockQuantFactory.create(self.env, product=self.part, quantity=2)

        self.assertEqual(self._on_hand(), 2)

    def test_picking_not_confirmed_for_its_operation(self) -> None:
        picking = PickingFactory.create(self.env, product=self.part, quantity=3)

        self.assertEqual(picking.picking_type_id, self.warehouse.out_type_id)
        self.assertEqual(picking.state, "confirmed")
        self.assertEqual(picking.location_id, self.warehouse.lot_stock_id)
        self.assertEqual(picking.move_ids.product_uom_qty, 3)

    def test_validated_delivery_leaves_stock_unchanged(self) -> None:
        StockQuantFactory.create(self.env, product=self.part, quantity=5)
        picking = PickingFactory.create(self.env, product=self.part, quantity=3)

        PickingFactory.validate(picking)

        self.assertEqual(picking.state, "done")
        self.assertEqual(self._on_hand(), 2)

    def test_validation_skips_moves_left_unpicked(self) -> None:
        second_part = ProductFactory.create(self.env, is_storable=True).product_variant_id
        for part in (self.part, second_part):
            StockQuantFactory.create(self.env, product=part, quantity=2)
        picking = PickingFactory.create(
            self.env,
            move_ids=[Command.create({"product_id": part.id, "product_uom_qty": 2}) for part in (self.part, second_part)],
        )
        picking.action_assign()
        picking.move_ids[0].picked = True

        PickingFactory.validate(picking)

        self.assertEqual(picking.move_ids.mapped("state"), ["done", "done"])

    def test_short_delivery_passes_validation_silently(self) -> None:
        for backorder_policy in ("ask", "always", "never"):
            with self.subTest(backorder_policy=backorder_policy):
                self.warehouse.out_type_id.create_backorder = backorder_policy
                part = ProductFactory.create(self.env, is_storable=True).product_variant_id
                StockQuantFactory.create(self.env, product=part, quantity=1)
                picking = PickingFactory.create(self.env, product=part, quantity=3)

                with self.assertRaisesRegex(AssertionError, "1.0 of 3.0"):
                    PickingFactory.validate(picking)

                self.assertEqual(picking.state, "assigned")
