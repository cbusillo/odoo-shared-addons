from __future__ import annotations

import json
import logging
import time
import urllib.request
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, replace
from dataclasses import field as dataclass_field
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from http import HTTPStatus
from http.client import HTTPException
from typing import Any, Final

from lxml import etree

from .ebay_client import ERROR_ID, MARKETPLACE_ID, SCOPE_PREFIX, EbayApiError, EbayConnectionError, EbayOAuthClient
from .ebay_listing import listing_number

_logger = logging.getLogger(__name__)

BUYER_SCOPES: Final = (f"{SCOPE_PREFIX}buy.order.read", f"{SCOPE_PREFIX}commerce.identity.readonly")
GRAPHQL_PATH: Final = "/graphql"
PAGE_SIZE: Final = 100
IDS_PER_REQUEST: Final = 100
TRADING_PATH: Final = "/ws/api.dll"
TRADING_NAMESPACE: Final = "urn:ebay:apis:eBLBaseComponents"
LISTING_LOOKUP_BUDGET_SECONDS: Final = 8
LISTING_REQUEST_TIMEOUT_SECONDS: Final = 2

# https://developer.ebay.com/develop/api/spec/buy_order.graphqls
ORDER_FIELDS: Final = """
fragment BuyerFulfillment on LogisticsFulfillmentExecution {
  logisticsExecutionSteps {
    __typename
    ... on ShippingStep {
      estimate { ...BuyerDeliveryEstimate }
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
fragment BuyerDeliveryEstimate on LogisticsFulfillmentEstimate {
  earliestFulfillmentAt latestFulfillmentAt
}
fragment BuyerRefund on RefundAdjustment {
  adjustmentId
  state { __typename }
  refund {
    refundStatus { __typename }
    buyerRefundBreakdown { netRefundAmount { original { value currency } } }
  }
}
fragment BuyerAdjustment on CancellationAdjustment {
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
  cancellations { ...BuyerAdjustment }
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
fragment BuyerPaymentAdjustment on PaymentAdjustment {
  adjustmentId
  state { __typename }
}
fragment BuyerOrder on Order {
  orderId
  confirmedAt
  updatedAt
  orderState { __typename }
  cancellations { ...BuyerAdjustment }
  refunds { ...BuyerRefund }
  paymentAdjustments { ...BuyerPaymentAdjustment }
  orderLineItems { ...BuyerLine }
  totals {
    orderTotal { original { value currency } }
    buyerRunningTotal { original { value currency } }
    shippingTotal { original { value currency } }
    taxTotal { original { value currency } }
    packageHandlingTotal { original { value currency } }
  }
  logistics {
    fulfillmentExecution { ...BuyerFulfillment }
    fulfillmentPlan {
      logisticsPlanSteps {
        __typename
        ... on ShippingStep { estimate { ...BuyerDeliveryEstimate } }
      }
    }
  }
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
    def __init__(self, message: str, *, field_name: str = "order") -> None:
        super().__init__(message)
        self.field_name = field_name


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
class BuyerAdjustment:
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
    cancellations: tuple[BuyerAdjustment, ...]
    refunds: tuple[BuyerRefund, ...]
    expected_delivery_at: datetime | None = None
    listing_title: str | None = None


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
    payment_adjustments: tuple[BuyerAdjustment, ...]
    cancellations: tuple[BuyerAdjustment, ...]
    refunds: tuple[BuyerRefund, ...]
    expected_delivery_at: datetime | None = None


@dataclass(frozen=True)
class BuyerPurchaseResult:
    orders: list[BuyerOrder] = dataclass_field(repr=False)
    skipped_fields: tuple[str, ...]


class EbayBuyerClient(EbayOAuthClient):
    _scopes = BUYER_SCOPES

    def get_purchases(self, start: datetime, end: datetime, *, by_updated_date: bool = False) -> list[BuyerOrder]:
        return self._read_purchases(start, end, by_updated_date=by_updated_date, skip_malformed=False).orders

    def get_purchases_with_skips(self, start: datetime, end: datetime, *, by_updated_date: bool = False) -> BuyerPurchaseResult:
        result = self._read_purchases(start, end, by_updated_date=by_updated_date, skip_malformed=True)
        if result.skipped_fields:
            _logger.warning(
                "Skipped %s malformed eBay buyer orders (fields: %s)",
                len(result.skipped_fields),
                ", ".join(sorted(set(result.skipped_fields))),
            )
        return result

    def _read_purchases(self, start: datetime, end: datetime, *, by_updated_date: bool, skip_malformed: bool) -> BuyerPurchaseResult:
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
        skipped_fields: list[str] = []
        seen_cursors: set[str] = set()
        while True:
            data = self._query(BUYER_ORDERS_QUERY, page_input)
            page = _object(_object(data.get("orders")).get("buyerOrders"))
            records = _record_list(page.get("orders")) if skip_malformed else _records(page.get("orders"))
            for order in records:
                try:
                    parsed = _parse_order(order)
                except EbayBuyerResponseError as error:
                    if not skip_malformed:
                        raise
                    skipped_fields.append(error.field_name)
                else:
                    orders.append(parsed)
            next_cursor = _nullable_text(_object(page.get("pagination")), "nextCursor", allow_empty=True)
            if not next_cursor:
                return BuyerPurchaseResult(self._with_order_titles(orders), tuple(skipped_fields))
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
        return self._with_order_titles(orders)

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
        titles = self._listing_titles(lines)
        return [_with_title(line, titles) for line in lines]

    def _with_order_titles(self, orders: list[BuyerOrder]) -> list[BuyerOrder]:
        titles = self._listing_titles(line for order in orders for line in order.lines)
        return [replace(order, lines=tuple(_with_title(line, titles) for line in order.lines)) for order in orders]

    def _listing_titles(self, lines: Iterable[BuyerOrderLine]) -> dict[str, str | None]:
        numbers = dict.fromkeys(number for line in lines if (number := _line_listing_number(line)))
        titles: dict[str, str | None] = {}
        deadline = time.monotonic() + LISTING_LOOKUP_BUDGET_SECONDS
        for number in numbers:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            try:
                titles[number] = self._get_listing_title(number, timeout=min(remaining, LISTING_REQUEST_TIMEOUT_SECONDS))
            except (EbayApiError, EbayConnectionError, HTTPException, OSError) as error:
                _logger.info("Stopped optional eBay listing lookups (%s)", type(error).__name__)
                break
        return titles

    def _get_listing_title(self, number: str, *, timeout: float) -> str | None:
        try:
            request = urllib.request.Request(
                f"{self._hosts.api}{TRADING_PATH}",
                data=(
                    f'<GetItemRequest xmlns="{TRADING_NAMESPACE}"><ItemID>{number}</ItemID>'
                    "<OutputSelector>Ack</OutputSelector><OutputSelector>Title</OutputSelector>"
                    "<OutputSelector>ErrorCode</OutputSelector></GetItemRequest>"
                ).encode(),
                headers={
                    "Content-Type": "text/xml; charset=utf-8",
                    "X-EBAY-API-CALL-NAME": "GetItem",
                    "X-EBAY-API-COMPATIBILITY-LEVEL": "1477",
                    "X-EBAY-API-SITEID": "0",
                    "X-EBAY-API-IAF-TOKEN": self._access_token,
                },
            )
            answer = self._request(request, timeout=timeout)
            if answer.status == HTTPStatus.NOT_FOUND:
                return None
            if answer.status != HTTPStatus.OK:
                raise EbayApiError(answer.status, TRADING_PATH, ())
            # noinspection PyTypeChecker
            response = etree.fromstring(answer.body, parser=etree.XMLParser(resolve_entities=False, no_network=True))
        except etree.XMLSyntaxError as error:
            _logger.info("eBay listing title lookup unavailable (%s)", type(error).__name__)
            return None
        ns = {"ebay": TRADING_NAMESPACE}
        if response.findtext("ebay:Ack", namespaces=ns) in ("Success", "Warning"):
            return response.findtext("ebay:Item/ebay:Title", default="", namespaces=ns).strip() or None
        codes = [code for code in response.xpath("ebay:Errors/ebay:ErrorCode/text()", namespaces=ns) if ERROR_ID.fullmatch(code)]
        _logger.info("eBay listing title lookup declined (%s)", ", ".join(codes) or "no error id")
        return None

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


def _line_listing_number(line: BuyerOrderLine) -> str | None:
    return listing_number(line.item_rest_id) or listing_number(line.item_id)


def _with_title(line: BuyerOrderLine, titles: dict[str, str | None]) -> BuyerOrderLine:
    number = _line_listing_number(line)
    title = titles.get(number) if number else None
    return replace(line, listing_title=title) if title else line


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


def _object(value: object, *, field_name: str = "order") -> dict[str, Any]:
    if not isinstance(value, dict):
        raise EbayBuyerResponseError("eBay returned an incomplete buyer response", field_name=field_name)
    return value


def _record_list(value: object, *, field_name: str = "order") -> list[Any]:
    if not isinstance(value, list):
        raise EbayBuyerResponseError("eBay returned an incomplete buyer record list", field_name=field_name)
    return value


def _records(value: object, *, field_name: str = "order") -> list[dict[str, Any]]:
    return [_object(record, field_name=field_name) for record in _record_list(value, field_name=field_name)]


def _text(value: object, *, field_name: str = "order") -> str:
    if not isinstance(value, str) or not value.strip():
        raise EbayBuyerResponseError("eBay omitted a required buyer response value", field_name=field_name)
    return value


def _nullable_text(record: dict[str, Any], key: str, *, allow_empty: bool = False) -> str | None:
    value = _optional_field(record, key)
    if value is None or (allow_empty and value == ""):
        return None
    return _text(value, field_name=key)


def _amount(value: object, *, field_name: str) -> BuyerAmount:
    original = _object(_object(value, field_name=field_name).get("original"), field_name=field_name)
    try:
        amount = Decimal(str(original.get("value")))
    except InvalidOperation:
        raise EbayBuyerResponseError("eBay returned an invalid purchase amount", field_name=field_name) from None
    if not amount.is_finite():
        raise EbayBuyerResponseError("eBay returned a non-finite purchase amount", field_name=field_name)
    return BuyerAmount(amount, _text(original.get("currency"), field_name=field_name))


def _packages(owner: dict[str, Any]) -> Iterator[BuyerPackage]:
    for execution in _nullable_records(owner, "fulfillmentExecution"):
        for step in _nullable_records(execution, "logisticsExecutionSteps"):
            if _text(step.get("__typename"), field_name="__typename") != "ShippingStep":
                continue
            shipping = _object(step.get("planOrExecution"), field_name="planOrExecution")
            if _text(shipping.get("__typename"), field_name="__typename") != "ShippingExecutionList":
                continue
            for package in _records(shipping.get("executions"), field_name="executions"):
                yield BuyerPackage(
                    _nullable_text(package, "shippingCarrier", allow_empty=True),
                    _nullable_text(package, "trackingNumber", allow_empty=True),
                    tuple(
                        _text(reference.get("orderLineItemId"), field_name="orderLineItemId")
                        for reference in _nullable_records(package, "lineItemReferences")
                        if _text(reference.get("__typename"), field_name="__typename") == "OrderLineItem"
                    ),
                )


def _delivery_timestamp(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        result = datetime.fromisoformat(value)
    except ValueError:
        return None
    return result if result.tzinfo else None


def _delivery_estimate(fulfillment: dict[str, Any], steps_field: str) -> datetime | None:
    steps = _nullable_records(fulfillment, steps_field)
    if not steps or steps[-1].get("__typename") != "ShippingStep":
        return None
    estimate = steps[-1].get("estimate")
    if not isinstance(estimate, dict):
        return None
    return _delivery_timestamp(estimate.get("latestFulfillmentAt")) or _delivery_timestamp(estimate.get("earliestFulfillmentAt"))


def _execution_delivery(owner: dict[str, Any]) -> datetime | None:
    dates: list[datetime] = []
    for execution in _nullable_records(owner, "fulfillmentExecution"):
        date = _delivery_estimate(execution, "logisticsExecutionSteps")
        if date is None:
            return None
        dates.append(date)
    return max(dates, default=None)


def _order_delivery(logistics: dict[str, Any]) -> datetime | None:
    plans = logistics.get("fulfillmentPlan")
    planned = (
        _delivery_estimate(plans[0], "logisticsPlanSteps")
        if isinstance(plans, list) and len(plans) == 1 and isinstance(plans[0], dict)
        else None
    )
    return _execution_delivery(logistics) or planned


def _charges(totals: dict[str, Any]) -> BuyerCharges:
    return BuyerCharges(
        _amount(totals.get("shippingTotal"), field_name="shippingTotal"),
        _amount(totals.get("taxTotal"), field_name="taxTotal"),
        _amount(totals.get("packageHandlingTotal"), field_name="packageHandlingTotal"),
    )


def _optional_field(record: dict[str, Any], key: str) -> Any:
    if key not in record:
        raise EbayBuyerResponseError("eBay omitted a requested buyer purchase field", field_name=key)
    return record[key]


def _nullable_records(owner: dict[str, Any], field: str) -> list[dict[str, Any]]:
    value = _optional_field(owner, field)
    return [] if value is None else _records(value, field_name=field)


def _state(value: object, *, field_name: str) -> str:
    return _text(_object(value, field_name=field_name).get("__typename"), field_name=field_name)


def _adjustments(owner: dict[str, Any], field: str) -> tuple[BuyerAdjustment, ...]:
    return tuple(
        BuyerAdjustment(
            _text(adjustment.get("adjustmentId"), field_name="adjustmentId"), _state(adjustment.get("state"), field_name="state")
        )
        for adjustment in _nullable_records(owner, field)
    )


def _refunds(owner: dict[str, Any]) -> tuple[BuyerRefund, ...]:
    refunds = []
    for adjustment in _nullable_records(owner, "refunds"):
        refund = _object(adjustment.get("refund"), field_name="refund")
        refunds.append(
            BuyerRefund(
                _text(adjustment.get("adjustmentId"), field_name="adjustmentId"),
                _state(adjustment.get("state"), field_name="state"),
                _state(refund.get("refundStatus"), field_name="refundStatus"),
                _amount(
                    _object(refund.get("buyerRefundBreakdown"), field_name="buyerRefundBreakdown").get("netRefundAmount"),
                    field_name="netRefundAmount",
                ),
            )
        )
    return tuple(refunds)


def _parse_order(value: object) -> BuyerOrder:
    order = _object(value)
    number = _text(order.get("orderId"), field_name="orderId")
    lines = _records(order.get("orderLineItems"), field_name="orderLineItems")
    if not lines:
        raise EbayBuyerResponseError("eBay returned a purchase without order lines", field_name="orderLineItems")
    totals = _object(order.get("totals"), field_name="totals")
    running_total = _optional_field(totals, "buyerRunningTotal")
    logistics = _object(order.get("logistics"), field_name="logistics")
    return BuyerOrder(
        number,
        _nullable_text(order, "confirmedAt"),
        tuple(_parse_line(line, number) for line in lines),
        _amount(totals.get("orderTotal"), field_name="orderTotal"),
        tuple(_packages(logistics)),
        _text(order.get("updatedAt"), field_name="updatedAt"),
        _state(order.get("orderState"), field_name="orderState"),
        _charges(totals),
        _amount(running_total, field_name="buyerRunningTotal") if running_total is not None else None,
        _adjustments(order, "paymentAdjustments"),
        _adjustments(order, "cancellations"),
        _refunds(order),
        _order_delivery(logistics),
    )


def _parse_line(line: dict[str, Any], order_number: str) -> BuyerOrderLine:
    item = _object(line.get("lineItem"), field_name="lineItem")
    item_id = item_rest_id = seller_sku = quantity = None
    if _text(item.get("__typename"), field_name="__typename") == "ContractListingItem":
        listing_item = _object(item.get("item"), field_name="item")
        item_id = _text(listing_item.get("itemId"), field_name="itemId")
        item_rest_id = _nullable_text(listing_item, "itemIdRestReference", allow_empty=True)
        sku = _optional_field(item, "itemSku")
        if sku is not None:
            seller_sku = _nullable_text(_object(sku, field_name="itemSku"), "sellerSku", allow_empty=True)
        quantity = item.get("quantity")
        if type(quantity) is not int or quantity < 1:
            raise EbayBuyerResponseError("eBay returned an invalid listing quantity", field_name="quantity")
    seller = _object(line.get("seller"), field_name="seller")
    if not seller.get("userId"):
        raise EbayBuyerResponseError("eBay omitted the seller ID. Check the seller identity scope.", field_name="userId")
    totals = _object(line.get("lineItemTotals"), field_name="lineItemTotals")
    return BuyerOrderLine(
        order_number,
        _text(line.get("orderLineItemId"), field_name="orderLineItemId"),
        item_id,
        quantity,
        _text(seller.get("userId"), field_name="userId"),
        _nullable_text(seller, "username", allow_empty=True),
        _amount(totals.get("subtotal"), field_name="subtotal"),
        _amount(totals.get("lineItemTotal"), field_name="lineItemTotal"),
        tuple(_packages(line)),
        item_rest_id,
        seller_sku,
        _charges(totals),
        _adjustments(line, "cancellations"),
        _refunds(line),
        _execution_delivery(line),
    )
