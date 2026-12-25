import json
import os
from copy import deepcopy
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest.mock import patch
from urllib.request import Request

from odoo.addons.ebay_connector_core.services import ebay_buyer
from odoo.addons.ebay_connector_core.services.ebay_buyer import BUYER_SCOPES, EbayBuyerClient, EbayBuyerResponseError
from odoo.addons.ebay_connector_core.services.ebay_client import (
    PRODUCTION,
    EbayApiError,
    EbayConnectionError,
    EbayCredentials,
    HttpAnswer,
)
from odoo.addons.ebay_connector_core.tests.fixtures.fake_ebay import FakeSend, answer, sent_form
from odoo.tests import TransactionCase

WINDOW_START = datetime(2026, 10, 1, tzinfo=UTC)
WINDOW_END = datetime(2026, 11, 1, tzinfo=UTC)


def _fixture(name: str) -> dict[str, Any]:
    return json.loads((Path(__file__).parent / "fixtures" / name).read_text())


def _first_page() -> dict[str, Any]:
    return _fixture("buyer_orders.json")


def _first_order(response: dict[str, Any]) -> dict[str, Any]:
    return _buyer_page(response)["orders"][0]


def _buyer_page(response: dict[str, Any]) -> dict[str, Any]:
    return response["data"]["orders"]["buyerOrders"]


def _request_body(request: Request) -> bytes:
    data = request.data
    assert isinstance(data, bytes)
    return data


class TestEbayBuyer(TransactionCase):
    def setUp(self) -> None:
        super().setUp()
        self.enterContext(patch.dict(os.environ, {"PLATFORM_INSTANCE": "prod"}))

    @staticmethod
    def _client(*responses: dict[str, Any] | HttpAnswer) -> tuple[EbayBuyerClient, FakeSend]:
        send = FakeSend(
            [
                answer(200, {"access_token": "buyer-access-fixture", "expires_in": 7200}),
                *(response if isinstance(response, HttpAnswer) else answer(200, response) for response in responses),
            ]
        )
        client = EbayBuyerClient(EbayCredentials(PRODUCTION, "buyer-app-fixture", "buyer-secret-fixture", "buyer-refresh"), send)
        return client, send

    def test_cursor_keeps_all_orders_and_multiple_packages(self) -> None:
        first = _first_page()
        later = _first_page()
        later_order = _first_order(later)
        later_order["orderId"] = "second-order"
        later_order["orderLineItems"][0]["fulfillmentExecution"] = later_order["logistics"]["fulfillmentExecution"]
        later_order["logistics"]["fulfillmentExecution"] = None
        later["data"]["orders"]["buyerOrders"]["pagination"]["nextCursor"] = None
        title = HttpAnswer(
            200,
            b'<GetItemResponse xmlns="urn:ebay:apis:eBLBaseComponents">'
            b"<Ack>Success</Ack><Item><Title>Chromebook hinge</Title></Item></GetItemResponse>",
        )
        client, send = self._client(first, later, title)

        orders = client.get_purchases(WINDOW_START, WINDOW_END, by_updated_date=True)

        self.assertEqual([order.order_number for order in orders], [_first_order(first)["orderId"], "second-order"])
        expected_tracking = ["fixture-tracking-1", "fixture-tracking-2"]
        self.assertEqual([package.tracking_number for package in orders[0].packages], expected_tracking)
        self.assertEqual([package.tracking_number for package in orders[1].lines[0].packages], expected_tracking)
        line = orders[0].lines[0]
        self.assertEqual(orders[0].packages[0].line_ids, (line.line_id,))
        self.assertEqual(line.seller_id, "fixture-seller-id")
        self.assertEqual(line.seller_username, "fixture-seller")
        self.assertEqual(line.item_id, _first_order(first)["orderLineItems"][0]["lineItem"]["item"]["itemId"])
        self.assertEqual(line.quantity, 1)
        self.assertEqual((line.subtotal.value, line.total.value, line.total.currency), (Decimal("18.50"), Decimal("21.75"), "USD"))

        refresh, first_query, next_query, listing = send.requests
        self.assertEqual([order.lines[0].listing_title for order in orders], ["Chromebook hinge"] * 2)
        self.assertEqual(listing.get_header("X-ebay-api-iaf-token"), "buyer-access-fixture")
        self.assertIn(b"<ItemID>100000000001</ItemID>", _request_body(listing))
        self.assertEqual(sent_form(refresh)["scope"], [" ".join(BUYER_SCOPES)])
        self.assertEqual(sent_form(refresh)["refresh_token"], ["buyer-refresh"])
        self.assertEqual(first_query.full_url, "https://graphqlapi.ebay.com/graphql")
        filters = json.loads(_request_body(first_query))["variables"]["input"]["ordersFirstPage"]["filter"]
        self.assertEqual(filters["dateRange"]["dateType"], "UPDATED")
        self.assertEqual(filters["sort"]["sortField"], "UPDATED_AT")
        self.assertTrue(filters["filter"]["includeCancelled"])
        next_input = json.loads(_request_body(next_query))["variables"]["input"]["ordersPage"]
        self.assertEqual(next_input["pageCursor"], first["data"]["orders"]["buyerOrders"]["pagination"]["nextCursor"])

    def test_buyer_charges_and_post_purchase_adjustments_are_kept(self) -> None:
        response = _first_page()
        source = _first_order(response)
        source["orderState"] = {"__typename": "OrderCancelled"}
        source["cancellations"] = [{"adjustmentId": "sample-cancel", "state": {"__typename": "OrderAdjustmentCompleted"}}]
        source["paymentAdjustments"] = [{"adjustmentId": "sample-extra-charge", "state": {"__typename": "OrderAdjustmentCreated"}}]
        source["orderLineItems"][0]["refunds"] = [
            {
                "adjustmentId": "sample-refund",
                "state": {"__typename": "OrderAdjustmentCompleted"},
                "refund": {
                    "refundStatus": {"__typename": "RefundCompleted"},
                    "buyerRefundBreakdown": {"netRefundAmount": {"original": {"value": "4.75", "currency": "USD"}}},
                },
            }
        ]
        response["data"]["orders"]["buyerOrders"]["pagination"]["nextCursor"] = None
        client, _send = self._client(response, HttpAnswer(503, b""))
        [order] = client.get_purchases(WINDOW_START, WINDOW_END)
        [line] = order.lines
        [refund] = line.refunds
        self.assertEqual(order.state, "OrderCancelled")
        self.assertEqual(order.cancellations[0].adjustment_id, "sample-cancel")
        self.assertEqual(order.cancellations[0].state, "OrderAdjustmentCompleted")
        self.assertEqual((order.charges.shipping.value, line.charges.tax.value), (Decimal("2"), Decimal("1.25")))
        assert order.running_total is not None
        self.assertEqual(order.running_total.value, Decimal("21.75"))
        self.assertEqual(order.updated_at, source["updatedAt"])
        self.assertEqual(order.payment_adjustments[0].state, "OrderAdjustmentCreated")
        self.assertEqual(line.item_rest_id, "v1|100000000001|0")
        self.assertEqual(line.seller_sku, "SAMPLE-PART-1")
        self.assertIsNone(line.listing_title)
        self.assertEqual((refund.status, refund.net_amount.value), ("RefundCompleted", Decimal("4.75")))

    def test_pre_shipment_estimate_uses_final_shipping_leg(self) -> None:
        response = _first_page()
        response["data"]["orders"]["buyerOrders"]["pagination"]["nextCursor"] = None
        logistics = _first_order(response)["logistics"]
        logistics["fulfillmentExecution"] = [
            {"logisticsExecutionSteps": [{"__typename": "ShippingStep", "estimate": None}]},
            {
                "logisticsExecutionSteps": [
                    {"__typename": "ShippingStep", "estimate": {"latestFulfillmentAt": "2026-12-28T17:00:00Z"}}
                ]
            },
        ]
        for execution in logistics["fulfillmentExecution"]:
            execution["logisticsExecutionSteps"][0]["planOrExecution"] = {"__typename": "ShippingPlan"}
        logistics["fulfillmentPlan"] = [
            {
                "logisticsPlanSteps": [
                    {"__typename": "ShippingStep", "estimate": {"latestFulfillmentAt": "2026-12-28T17:00:00Z"}},
                    {"__typename": "ShippingStep", "estimate": {"latestFulfillmentAt": "2026-12-30T17:00:00-05:00"}},
                ],
            }
        ]
        client, _send = self._client(response, HttpAnswer(404, b""))
        [order] = client.get_purchases(WINDOW_START, WINDOW_END)
        self.assertEqual(order.expected_delivery_at, datetime(2026, 12, 30, 22, tzinfo=UTC))

    def test_listing_outage_keeps_orders_without_more_lookup_attempts(self) -> None:
        response = _first_page()
        page = response["data"]["orders"]["buyerOrders"]
        page["pagination"]["nextCursor"] = None
        first = page["orders"][0]
        next_line = dict(first["orderLineItems"][0])
        next_line["orderLineItemId"] = "second-line"
        next_line["lineItem"] = dict(next_line["lineItem"], item={"itemId": "100000000002", "itemIdRestReference": None})
        first["orderLineItems"].append(next_line)
        client, send = self._client(response, HttpAnswer(503, b""))

        [order] = client.get_purchases(WINDOW_START, WINDOW_END)

        self.assertEqual(len(order.lines), 2)
        self.assertEqual([line.listing_title for line in order.lines], [None, None])
        self.assertEqual(len(send.requests), 3)

    def test_omitted_refunds_cannot_look_like_an_order_without_refunds(self) -> None:
        response = _first_page()
        del _first_order(response)["orderLineItems"][0]["refunds"]
        client, _send = self._client(response)
        with self.assertRaises(EbayBuyerResponseError):
            client.get_purchases(WINDOW_START, WINDOW_END)

    def test_http_success_with_identity_scope_error_fails_entire_window(self) -> None:
        client, _send = self._client(_first_page(), _fixture("buyer_identity_scope_error.json"))
        with self.assertRaisesRegex(EbayBuyerResponseError, "identity scopes"):
            client.get_purchases(WINDOW_START, WINDOW_END)

    def test_graphql_error_reports_numeric_code_without_echoing_response_text(self) -> None:
        client, _send = self._client({"errors": [{"message": "private fixture", "extensions": {"code": 1234}}]})
        with self.assertRaises(EbayBuyerResponseError) as caught:
            client.get_purchases(WINDOW_START, WINDOW_END)
        self.assertIn("1234", str(caught.exception))
        self.assertNotIn("private fixture", str(caught.exception))

    def test_missing_cursor_cannot_turn_partial_page_into_success(self) -> None:
        partial = _first_page()
        del partial["data"]["orders"]["buyerOrders"]["pagination"]["nextCursor"]
        client, _send = self._client(partial)
        with self.assertRaises(EbayBuyerResponseError):
            client.get_purchases(WINDOW_START, WINDOW_END)

    def test_repeated_cursor_cannot_loop_indefinitely(self) -> None:
        client, _send = self._client(_first_page(), _first_page())
        with self.assertRaisesRegex(EbayBuyerResponseError, "repeated"):
            client.get_purchases(WINDOW_START, WINDOW_END)

    def test_missing_seller_id_cannot_look_like_an_anonymous_purchase(self) -> None:
        response = _first_page()
        _first_order(response)["orderLineItems"][0]["seller"]["userId"] = None
        client, _send = self._client(response)
        with self.assertRaisesRegex(EbayBuyerResponseError, "seller ID"):
            client.get_purchases(WINDOW_START, WINDOW_END)

    def test_purchase_window_keeps_good_orders_on_both_sides_of_a_skip(self) -> None:
        response = _first_page()
        first = _first_order(response)
        last = deepcopy(first)
        last["orderId"] = "another-valid-order"
        bad = deepcopy(first)
        bad.update(orderId="fake-bad-order", buyer="fake-buyer", shippingAddress="fake-address")
        line = bad["orderLineItems"][0]
        del line["orderLineItemId"]
        line["seller"]["username"] = "fake-bad-seller"
        line["lineItem"]["title"] = "fake-bad-title"
        bad["totals"]["orderTotal"]["original"]["value"] = "98765.43"
        packages = bad["logistics"]["fulfillmentExecution"][0]["logisticsExecutionSteps"][0]["planOrExecution"]["executions"]
        packages[0]["trackingNumber"] = "fake-bad-tracking"
        _buyer_page(response).update(orders=[first, bad, last], pagination={"nextCursor": None})
        client, _send = self._client(response, HttpAnswer(200, b"not XML"))

        with self.assertLogs(ebay_buyer.__name__, "WARNING") as logs:
            result = client.get_purchases_with_skips(WINDOW_START, WINDOW_END)

        self.assertEqual([order.order_number for order in result.orders], [first["orderId"], last["orderId"]])
        self.assertEqual(result.skipped_fields, ("orderLineItemId",))
        self.assertIn("orderLineItemId", logs.output[0])
        diagnostics = repr(result) + "\n".join(logs.output)
        self.assertNotIn(first["orderId"], diagnostics)
        self.assertNotIn("fake-", diagnostics)
        self.assertNotIn("98765.43", diagnostics)

    def test_purchase_window_keeps_orders_when_a_later_page_has_a_skip(self) -> None:
        first = _first_page()
        later = _first_page()
        _buyer_page(later)["pagination"]["nextCursor"] = None
        del _first_order(later)["totals"]["orderTotal"]
        client, _send = self._client(first, later, HttpAnswer(200, b"not XML"))

        with self.assertLogs(ebay_buyer.__name__, "WARNING"):
            result = client.get_purchases_with_skips(WINDOW_START, WINDOW_END, by_updated_date=True)

        self.assertEqual([order.order_number for order in result.orders], [_first_order(first)["orderId"]])
        self.assertEqual(result.skipped_fields, ("orderTotal",))

    def test_purchase_window_reports_each_skip_when_all_orders_are_bad(self) -> None:
        response = _first_page()
        bad = _first_order(response)
        del bad["orderId"]
        _buyer_page(response).update(orders=[bad, None, deepcopy(bad)], pagination={"nextCursor": None})
        client, _send = self._client(response)

        with self.assertLogs(ebay_buyer.__name__, "WARNING"):
            result = client.get_purchases_with_skips(WINDOW_START, WINDOW_END)

        self.assertEqual(result.orders, [])
        self.assertEqual(result.skipped_fields, ("orderId", "order", "orderId"))

    def test_purchase_window_with_skips_raises_if_a_later_page_fails(self) -> None:
        first = _first_page()
        del _first_order(first)["orderId"]
        for response in (
            {"errors": [{"message": "fake GraphQL error"}]},
            {"data": {"orders": {"buyerOrders": {"orders": None, "pagination": {"nextCursor": None}}}}},
            {"data": {"orders": {"buyerOrders": {"orders": [], "pagination": {}}}}},
            first,
        ):
            with self.subTest(response=response):
                client, _send = self._client(first, response)
                with self.assertRaises(EbayBuyerResponseError):
                    client.get_purchases_with_skips(WINDOW_START, WINDOW_END)

    def test_purchase_window_with_skips_raises_on_later_http_failure(self) -> None:
        client, _send = self._client(_first_page(), HttpAnswer(503, b""))
        with self.assertRaises(EbayApiError):
            client.get_purchases_with_skips(WINDOW_START, WINDOW_END)

    def test_purchase_window_with_skips_propagates_programming_errors(self) -> None:
        client, _send = self._client(_first_page())
        with (
            patch.object(ebay_buyer, "_parse_order", side_effect=TypeError("fixture bug")),
            self.assertRaisesRegex(TypeError, "fixture bug"),
        ):
            client.get_purchases_with_skips(WINDOW_START, WINDOW_END)

    def test_orders_and_lines_by_id_use_the_same_purchase_fields(self) -> None:
        order = _first_order(_first_page())
        line = order["orderLineItems"][0] | {"orderReference": {"orderId": order["orderId"]}}
        client, send = self._client(
            {"data": {"ordersByIds": {"__typename": "OrdersByIdsSuccess", "orders": [order]}}},
            HttpAnswer(200, b"not XML"),
            {"data": {"orderLineItemsByIds": {"__typename": "OrderLineItemsByIdsSuccess", "lineItems": [line]}}},
            HttpAnswer(200, b'<GetItemResponse xmlns="urn:ebay:apis:eBLBaseComponents"><Ack>Failure</Ack></GetItemResponse>'),
        )
        orders = client.get_orders([order["orderId"]])
        lines = client.get_order_lines([line["orderLineItemId"]])
        self.assertEqual(tuple(lines), orders[0].lines)
        self.assertEqual(json.loads(_request_body(send.requests[1]))["variables"]["input"], {"orderIds": [order["orderId"]]})
        self.assertEqual(
            json.loads(_request_body(send.requests[3]))["variables"]["input"], {"lineItemIds": [line["orderLineItemId"]]}
        )

    def test_by_id_partial_failure_cannot_be_used_as_success(self) -> None:
        order = _first_order(_first_page())
        for result_type in ("OrdersByIdsPartialFailure", "OrdersByIdsSuccess"):
            with self.subTest(result_type=result_type):
                client, _send = self._client({"data": {"ordersByIds": {"__typename": result_type, "orders": [order]}}})
                with self.assertRaises(EbayBuyerResponseError):
                    client.get_orders([order["orderId"], "missing-order"])

    def test_refresh_with_narrower_scope_fails_before_reading_an_empty_window(self) -> None:
        send = FakeSend([answer(200, {"access_token": "buyer-access-fixture", "scope": BUYER_SCOPES[0]})])
        client = EbayBuyerClient(EbayCredentials(PRODUCTION, "buyer-app-fixture", "buyer-secret-fixture", "buyer-refresh"), send)
        with self.assertRaisesRegex(EbayConnectionError, "required OAuth scopes"):
            client.get_purchases(WINDOW_START, WINDOW_END)
        self.assertEqual(len(send.requests), 1)

    def test_production_lane_gate_is_checked_before_network(self) -> None:
        client, send = self._client(_first_page())
        with patch.dict(os.environ, {"PLATFORM_INSTANCE": "preview"}), self.assertRaises(EbayConnectionError):
            client.get_purchases(WINDOW_START, WINDOW_END)
        self.assertEqual(send.requests, [])
