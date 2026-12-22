from __future__ import annotations

import json
import urllib.request
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Final

from .ebay_client import MARKETPLACE_ID, SCOPE_PREFIX, EbayConnectionError, EbayOAuthClient

BUYER_SCOPES: Final = (f"{SCOPE_PREFIX}buy.order.read", f"{SCOPE_PREFIX}commerce.identity.readonly")
GRAPHQL_PATH: Final = "/graphql"
PAGE_SIZE: Final = 100
IDS_PER_REQUEST: Final = 100

# https://developer.ebay.com/develop/api/spec/buy_order.graphqls
ORDER_FIELDS: Final = """
fragment BuyerFulfillment on LogisticsFulfillmentExecution {
  logisticsExecutionSteps {
    __typename
    ... on ShippingStep {
      planOrExecution {
        __typename
        ... on ShippingExecutionList {
          executions {
            shippingCarrier trackingNumber
            lineItemReferences { __typename ... on OrderLineItem { orderLineItemId } }
          }
        }
      }
    }
  }
}
fragment BuyerRefund on RefundAdjustment {
  adjustmentId
  state { __typename }
  refund {
    refundStatus { __typename }
    buyerRefundBreakdown { netRefundAmount { original { value currency } } }
  }
}
fragment BuyerCancellation on CancellationAdjustment {
  adjustmentId
  state { __typename }
}
fragment BuyerLine on OrderLineItem {
  orderLineItemId
  lineItem {
    __typename
    ... on ContractListingItem {
      quantity
      item { itemId itemIdRestReference }
      itemSku { sellerSku }
    }
  }
  cancellations { ...BuyerCancellation }
  refunds { ...BuyerRefund }
  seller { userId username }
  lineItemTotals {
    subtotal { original { value currency } }
    lineItemTotal { original { value currency } }
    shippingTotal { original { value currency } }
    taxTotal { original { value currency } }
    packageHandlingTotal { original { value currency } }
  }
  fulfillmentExecution { ...BuyerFulfillment }
}
"""
ORDER_FRAGMENT: Final = """
fragment BuyerOrder on Order {
  orderId
  confirmedAt
  updatedAt
  orderState { __typename }
  cancellations { ...BuyerCancellation }
  refunds { ...BuyerRefund }
  orderLineItems { ...BuyerLine }
  totals {
    orderTotal { original { value currency } }
    buyerRunningTotal { original { value currency } }
    shippingTotal { original { value currency } }
    taxTotal { original { value currency } }
    packageHandlingTotal { original { value currency } }
  }
  logistics { fulfillmentExecution { ...BuyerFulfillment } }
}
"""
BUYER_ORDERS_QUERY: Final = (
    """
query BuyerOrders($input: OrdersInput!) {
  orders { buyerOrders(input: $input) {
    orders { ...BuyerOrder }
    pagination { nextCursor }
  } }
}
"""
    + ORDER_FRAGMENT
    + ORDER_FIELDS
)
ORDERS_BY_IDS_QUERY: Final = (
    """
query OrdersByIds($input: OrdersByIdsInput!) {
  ordersByIds(input: $input) {
    __typename
    ... on OrdersByIdsSuccess { orders { ...BuyerOrder } }
  }
}
"""
    + ORDER_FRAGMENT
    + ORDER_FIELDS
)
LINES_BY_IDS_QUERY: Final = (
    """
query OrderLineItemsByIds($input: OrderLineItemsByIdsInput!) {
  orderLineItemsByIds(input: $input) {
    __typename
    ... on OrderLineItemsByIdsSuccess { lineItems { ...BuyerLine orderReference { orderId } } }
  }
}
"""
    + ORDER_FIELDS
)


class EbayBuyerResponseError(Exception):
    pass


@dataclass(frozen=True)
class BuyerAmount:
    value: Decimal
    currency: str


@dataclass(frozen=True)
class BuyerPackage:
    carrier: str | None
    tracking_number: str | None
    line_ids: tuple[str, ...]


@dataclass(frozen=True)
class BuyerCharges:
    shipping: BuyerAmount
    tax: BuyerAmount
    handling: BuyerAmount


@dataclass(frozen=True)
class BuyerCancellation:
    adjustment_id: str
    state: str


@dataclass(frozen=True)
class BuyerRefund:
    adjustment_id: str
    state: str
    status: str
    net_amount: BuyerAmount


@dataclass(frozen=True)
class BuyerOrderLine:
    order_number: str
    line_id: str
    item_id: str | None
    quantity: int | None
    seller_id: str
    seller_username: str | None
    subtotal: BuyerAmount
    total: BuyerAmount
    packages: tuple[BuyerPackage, ...]
    item_rest_id: str | None
    seller_sku: str | None
    charges: BuyerCharges
    cancellations: tuple[BuyerCancellation, ...]
    refunds: tuple[BuyerRefund, ...]


@dataclass(frozen=True)
class BuyerOrder:
    order_number: str
    confirmed_at: str | None
    lines: tuple[BuyerOrderLine, ...]
    total: BuyerAmount
    packages: tuple[BuyerPackage, ...]
    updated_at: str
    state: str
    charges: BuyerCharges
    running_total: BuyerAmount | None
    cancellations: tuple[BuyerCancellation, ...]
    refunds: tuple[BuyerRefund, ...]


class EbayBuyerClient(EbayOAuthClient):
    _scopes = BUYER_SCOPES

    def get_purchases(self, start: datetime, end: datetime, *, by_updated_date: bool = False) -> list[BuyerOrder]:
        start_timestamp, end_timestamp = _utc_timestamp(start), _utc_timestamp(end)
        if end <= start:
            raise ValueError("The eBay purchase window must end after it starts")
        date_range = {
            "dateType": "UPDATED" if by_updated_date else "CONFIRMED",
            "dateTimeRange": {"startDateTime": start_timestamp, "endDateTime": end_timestamp},
        }
        page_input: dict[str, Any] = {
            "ordersFirstPage": {
                "filter": {
                    "dateRange": date_range,
                    "filter": {"includeCancelled": True},
                    "sort": {"sortField": "UPDATED_AT" if by_updated_date else "CONFIRMED_AT", "sortOrder": "ASC"},
                },
                "maxPageSize": PAGE_SIZE,
            }
        }
        orders: list[BuyerOrder] = []
        seen_cursors: set[str] = set()
        while True:
            data = self._query(BUYER_ORDERS_QUERY, page_input)
            page = _object(_object(data.get("orders")).get("buyerOrders"))
            orders.extend(_parse_order(order) for order in _records(page.get("orders")))
            next_cursor = _nullable_text(_object(page.get("pagination")), "nextCursor", allow_empty=True)
            if not next_cursor:
                return orders
            if next_cursor in seen_cursors:
                raise EbayBuyerResponseError("eBay repeated a buyer order page cursor")
            seen_cursors.add(next_cursor)
            page_input = {"ordersPage": {"pageCursor": next_cursor, "maxPageSize": PAGE_SIZE}}

    def get_orders(self, order_ids: Sequence[str]) -> list[BuyerOrder]:
        orders = []
        for order in self._records_by_id(
            order_ids, ORDERS_BY_IDS_QUERY, "orderIds", "ordersByIds", "OrdersByIdsSuccess", "orders", "orderId"
        ):
            orders.append(_parse_order(order))
        return orders

    def get_order_lines(self, line_ids: Sequence[str]) -> list[BuyerOrderLine]:
        lines = []
        for line in self._records_by_id(
            line_ids,
            LINES_BY_IDS_QUERY,
            "lineItemIds",
            "orderLineItemsByIds",
            "OrderLineItemsByIdsSuccess",
            "lineItems",
            "orderLineItemId",
        ):
            lines.append(_parse_line(line, _text(_object(line.get("orderReference")).get("orderId"))))
        return lines

    def _records_by_id(
        self,
        ids: Sequence[str],
        query: str,
        input_field: str,
        result_field: str,
        success_type: str,
        records_field: str,
        id_field: str,
    ) -> Iterator[dict[str, Any]]:
        unique_ids = list(dict.fromkeys(ids))
        for start in range(0, len(unique_ids), IDS_PER_REQUEST):
            batch = unique_ids[start : start + IDS_PER_REQUEST]
            data = self._query(query, {input_field: batch})
            result = _object(data.get(result_field))
            if result.get("__typename") != success_type:
                raise EbayBuyerResponseError("eBay could not return every requested purchase record")
            records = _records(result.get(records_field))
            if sorted(_text(record.get(id_field)) for record in records) != sorted(batch):
                raise EbayBuyerResponseError("eBay did not return the requested purchase IDs")
            yield from records

    def _query(self, query: str, query_input: dict[str, Any]) -> dict[str, Any]:
        if not self._hosts.graphql:
            raise EbayConnectionError("eBay Buy Order reads require the production eBay endpoint")
        request = urllib.request.Request(
            self._hosts.graphql + GRAPHQL_PATH,
            method="POST",
            data=json.dumps({"query": query, "variables": {"input": query_input}}).encode(),
            headers={
                "Authorization": f"Bearer {self._current_access_token()}",
                "Content-Type": "application/json",
                "Accept": "application/json",
                "X-EBAY-C-MARKETPLACE-ID": MARKETPLACE_ID,
            },
        )
        payload = self._request_json(request, GRAPHQL_PATH, exact_amounts=True)
        if "errors" in payload and payload["errors"] != []:
            raise _graphql_error(payload["errors"])
        return _object(payload.get("data"))


def _graphql_error(errors: object) -> EbayBuyerResponseError:
    codes: set[int] = set()
    seller_identity_failed = False
    for error in errors if isinstance(errors, list) else []:
        if not isinstance(error, dict):
            continue
        extensions = error.get("extensions")
        code = extensions.get("code") if isinstance(extensions, dict) else None
        if type(code) is int and 0 < code < 10**19:
            codes.add(code)
        path = error.get("path")
        if isinstance(path, list) and path[-2:] in (["seller", "userId"], ["seller", "username"]):
            seller_identity_failed = True
    message = "eBay returned GraphQL errors for the buyer query"
    if codes:
        message += f" (codes {', '.join(map(str, sorted(codes)))})"
    if seller_identity_failed:
        message += ". Check the buyer order and seller identity scopes."
    return EbayBuyerResponseError(message)


def _utc_timestamp(moment: datetime) -> str:
    if moment.utcoffset() is None:
        raise ValueError("The eBay purchase window requires timezone-aware datetimes")
    return moment.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _object(value: object) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise EbayBuyerResponseError("eBay returned an incomplete buyer response")
    return value


def _records(value: object) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        raise EbayBuyerResponseError("eBay returned an incomplete buyer record list")
    return [_object(record) for record in value]


def _text(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise EbayBuyerResponseError("eBay omitted a required buyer response value")
    return value


def _nullable_text(record: dict[str, Any], key: str, *, allow_empty: bool = False) -> str | None:
    if key not in record:
        raise EbayBuyerResponseError("eBay omitted a requested buyer response field")
    value = record[key]
    if value is None or (allow_empty and value == ""):
        return None
    return _text(value)


def _amount(value: object) -> BuyerAmount:
    original = _object(_object(value).get("original"))
    try:
        amount = Decimal(str(original.get("value")))
    except InvalidOperation:
        raise EbayBuyerResponseError("eBay returned an invalid purchase amount") from None
    if not amount.is_finite():
        raise EbayBuyerResponseError("eBay returned a non-finite purchase amount")
    return BuyerAmount(amount, _text(original.get("currency")))


def _packages(owner: dict[str, Any]) -> Iterator[BuyerPackage]:
    if "fulfillmentExecution" not in owner:
        raise EbayBuyerResponseError("eBay omitted buyer fulfillment data")
    for execution in _records(owner["fulfillmentExecution"] if owner["fulfillmentExecution"] is not None else []):
        if "logisticsExecutionSteps" not in execution:
            raise EbayBuyerResponseError("eBay omitted buyer logistics steps")
        steps = execution["logisticsExecutionSteps"]
        for step in _records(steps if steps is not None else []):
            if _text(step.get("__typename")) != "ShippingStep":
                continue
            shipping = _object(step.get("planOrExecution"))
            if _text(shipping.get("__typename")) != "ShippingExecutionList":
                continue
            for package in _records(shipping.get("executions")):
                if "lineItemReferences" not in package:
                    raise EbayBuyerResponseError("eBay omitted package line references")
                references = package["lineItemReferences"]
                yield BuyerPackage(
                    _nullable_text(package, "shippingCarrier", allow_empty=True),
                    _nullable_text(package, "trackingNumber", allow_empty=True),
                    tuple(
                        _text(reference.get("orderLineItemId"))
                        for reference in _records(references if references is not None else [])
                        if _text(reference.get("__typename")) == "OrderLineItem"
                    ),
                )


def _charges(totals: dict[str, Any]) -> BuyerCharges:
    return BuyerCharges(
        _amount(totals.get("shippingTotal")),
        _amount(totals.get("taxTotal")),
        _amount(totals.get("packageHandlingTotal")),
    )


def _optional_field(record: dict[str, Any], key: str) -> Any:
    if key not in record:
        raise EbayBuyerResponseError("eBay omitted a requested buyer purchase field")
    return record[key]


def _adjustments(owner: dict[str, Any], field: str) -> list[dict[str, Any]]:
    adjustments = _optional_field(owner, field)
    return [] if adjustments is None else _records(adjustments)


def _state(value: object) -> str:
    return _text(_object(value).get("__typename"))


def _cancellations(owner: dict[str, Any]) -> tuple[BuyerCancellation, ...]:
    return tuple(
        BuyerCancellation(_text(adjustment.get("adjustmentId")), _state(adjustment.get("state")))
        for adjustment in _adjustments(owner, "cancellations")
    )


def _refunds(owner: dict[str, Any]) -> tuple[BuyerRefund, ...]:
    refunds = []
    for adjustment in _adjustments(owner, "refunds"):
        refund = _object(adjustment.get("refund"))
        refunds.append(
            BuyerRefund(
                _text(adjustment.get("adjustmentId")),
                _state(adjustment.get("state")),
                _state(refund.get("refundStatus")),
                _amount(_object(refund.get("buyerRefundBreakdown")).get("netRefundAmount")),
            )
        )
    return tuple(refunds)


def _parse_order(order: dict[str, Any]) -> BuyerOrder:
    number = _text(order.get("orderId"))
    lines = _records(order.get("orderLineItems"))
    if not lines:
        raise EbayBuyerResponseError("eBay returned a purchase without order lines")
    totals = _object(order.get("totals"))
    running_total = _optional_field(totals, "buyerRunningTotal")
    return BuyerOrder(
        number,
        _nullable_text(order, "confirmedAt"),
        tuple(_parse_line(line, number) for line in lines),
        _amount(totals.get("orderTotal")),
        tuple(_packages(_object(order.get("logistics")))),
        _text(order.get("updatedAt")),
        _state(order.get("orderState")),
        _charges(totals),
        _amount(running_total) if running_total is not None else None,
        _cancellations(order),
        _refunds(order),
    )


def _parse_line(line: dict[str, Any], order_number: str) -> BuyerOrderLine:
    item = _object(line.get("lineItem"))
    item_id = item_rest_id = seller_sku = quantity = None
    if _text(item.get("__typename")) == "ContractListingItem":
        listing_item = _object(item.get("item"))
        item_id = _text(listing_item.get("itemId"))
        item_rest_id = _nullable_text(listing_item, "itemIdRestReference", allow_empty=True)
        sku = _optional_field(item, "itemSku")
        if sku is not None:
            seller_sku = _nullable_text(_object(sku), "sellerSku", allow_empty=True)
        quantity = item.get("quantity")
        if type(quantity) is not int or quantity < 1:
            raise EbayBuyerResponseError("eBay returned an invalid listing quantity")
    seller = _object(line.get("seller"))
    if not seller.get("userId"):
        raise EbayBuyerResponseError("eBay omitted the seller ID. Check the seller identity scope.")
    totals = _object(line.get("lineItemTotals"))
    return BuyerOrderLine(
        order_number,
        _text(line.get("orderLineItemId")),
        item_id,
        quantity,
        _text(seller.get("userId")),
        _nullable_text(seller, "username", allow_empty=True),
        _amount(totals.get("subtotal")),
        _amount(totals.get("lineItemTotal")),
        tuple(_packages(line)),
        item_rest_id,
        seller_sku,
        _charges(totals),
        _cancellations(line),
        _refunds(line),
    )
