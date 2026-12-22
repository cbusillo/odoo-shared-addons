from datetime import date, datetime
from unittest.mock import patch

from lxml import html
from odoo import Command
from odoo.tests import Form, HttpCase, tagged
from odoo.tests.common import new_test_user
from odoo.tools import mute_logger


@tagged("post_install", "-at_install")
class TestVendorQuote(HttpCase):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.vendor = cls.env["res.partner"].create({"name": "Sample quote supplier", "email": "vendor@example.invalid"})
        cls.buyer = new_test_user(cls.env, login="sample-quote-buyer", groups="purchase.group_purchase_user")
        cls.products = cls.env["product.product"].create(
            [{"name": "Sample quote adapter", "purchase_ok": True}, {"name": "Sample quote cable", "purchase_ok": True}]
        )
        cls.starting_prices = (112.37, 93.45)
        cls.order, cls.other_order = cls.env["purchase.order"].create(
            [
                {
                    "partner_id": cls.vendor.id,
                    "user_id": cls.buyer.id,
                    "order_line": [
                        Command.create({"product_id": product.id, "product_qty": 2, "price_unit": price})
                        for product, price in zip(cls.products, cls.starting_prices, strict=True)
                    ],
                }
                for _index in range(2)
            ]
        )
        cls.line, cls.blank = cls.order.order_line
        cls.quote_url = cls.order.get_portal_url()
        cls.token = cls.order.access_token

    def _form(self) -> dict[str, str]:
        page = self.url_open(self.quote_url)
        self.assertEqual(page.status_code, 200)
        controls = html.fromstring(page.content)
        hidden_values = {
            field.name: field.value for field in controls.xpath("//form[@id='vendor_quote_form']/input[@type='hidden']")
        }
        self.assertEqual(hidden_values["access_token"], self.token)
        return hidden_values

    def _submit(self, form: dict[str, str]) -> int:
        response = self.url_open(f"{self.order.access_url}/quote", data=form, allow_redirects=False)
        if response.status_code != 303:
            for price in self.starting_prices:
                self.assertNotIn(str(price), response.text)
        return response.status_code

    def test_quote_price_label_uses_the_lines_unit(self) -> None:
        unit = self.env.ref("uom.product_uom_unit")
        dozen = self.env.ref("uom.product_uom_dozen")
        self.line.uom_id = unit
        self.blank.uom_id = dozen
        with patch.object(type(self.order), "_vendor_quote_enabled", return_value=True):
            response = self.url_open(self.quote_url)
        self.assertEqual(response.status_code, 200)
        controls = html.fromstring(response.content)
        each_label = controls.xpath(f"//label[@for='price-{self.line.id}']")[0].text_content().strip()
        dozen_label = controls.xpath(f"//label[@for='price-{self.blank.id}']")[0].text_content().strip()
        self.assertTrue(each_label)
        self.assertNotIn(unit.display_name, each_label)
        self.assertIn(dozen.display_name, dozen_label)

    def test_submit_from_vendor_link_and_correct(self) -> None:
        with patch.object(type(self.order), "_vendor_quote_enabled", return_value=True):
            self.order.state = "sent"
            form = self._form()
            currency = self.order.currency_id
            unit = self.line.uom_id
            blank_values = (self.blank.price_unit, self.blank.date_planned)
            date_planned = date(2027, 1, 12)
            note = "Sample delivery note <handle with care>"
            self.assertEqual(
                self._submit(
                    {
                        **form,
                        f"price-{self.line.id}": "32.125",
                        f"date-{self.line.id}": date_planned.isoformat(),
                        f"note-{self.line.id}": note,
                        f"price-{self.blank.id}": "",
                        f"date-{self.blank.id}": "2027-01-19",
                    }
                ),
                303,
            )
            self.assertEqual(self.order.state, "sent")
            self.assertEqual(self.line.price_unit, 32.125)
            self.assertEqual(self.line.date_planned, self.line._convert_to_middle_of_day(date_planned))
            self.assertEqual((self.blank.price_unit, self.blank.date_planned), blank_values)
            self.assertEqual(self.order.currency_id, currency)
            self.assertEqual(self.line.uom_id, unit)
            activity = self.order.activity_ids
            self.assertEqual(activity.user_id, self.buyer)
            entry = self.order.message_ids.filtered(lambda message: "Sample delivery note" in message.body)
            self.assertEqual(entry.subtype_id, self.env.ref("mail.mt_note"))
            quoted, omitted = [item.text_content() for item in html.fromstring(entry.body).xpath(".//li")]
            for expected in (str(self.starting_prices[0]), "32.125", self.line.name, note):
                self.assertIn(expected, quoted)
            self.assertIn(self.blank.name, omitted)
            self.assertNotIn(str(self.starting_prices[1]), omitted)

            self.assertEqual(self._submit({**form, f"price-{self.line.id}": "90"}), 409)
            self.assertEqual(self._submit({**self._form(), f"price-{self.line.id}": "0"}), 303)
            self.assertEqual(self.order.activity_ids, activity)
            self.assertEqual(self.line.price_unit, 0)
            reopened = self.url_open(self.quote_url)
            self.assertNotIn("Sample delivery note", reopened.text)
            controls = html.fromstring(reopened.content)
            self.assertEqual(float(controls.get_element_by_id(f"price-{self.line.id}").value), 0)
            proposed_date = controls.get_element_by_id(f"date-{self.blank.id}").value
            self.assertEqual(proposed_date, "2027-01-19")
            self.assertEqual(
                self._submit({**self._form(), f"price-{self.blank.id}": "24.5", f"date-{self.blank.id}": proposed_date}), 303
            )
            self.assertEqual(self.blank.date_planned, self.blank._convert_to_middle_of_day(date.fromisoformat(proposed_date)))

    def test_form_shows_vendor_values_after_a_buyer_edits_the_quoted_line(self) -> None:
        with patch.object(type(self.order), "_vendor_quote_enabled", return_value=True):
            quote = self.url_open(self.quote_url)
            self.assertNotIn(str(self.starting_prices[0]), quote.text)
            self.assertFalse(html.fromstring(quote.content).get_element_by_id(f"price-{self.line.id}").value)
            note = "Use <the original carton> & keep the label"
            submitted_date = "2027-01-12"
            vendor_price = "32.125"
            fields = {
                f"price-{self.line.id}": vendor_price,
                f"date-{self.line.id}": submitted_date,
                f"note-{self.line.id}": note,
            }
            self.assertEqual(self._submit({**self._form(), **fields}), 303)
            buyer_price = 83.637
            buyer_date = datetime(2027, 2, 9, 12)
            self.line.write({"price_unit": buyer_price, "date_planned": buyer_date})
            quote = self.url_open(self.quote_url)
            controls = html.fromstring(quote.content)
            self.assertEqual(controls.get_element_by_id(f"price-{self.line.id}").value, vendor_price)
            self.assertEqual(controls.get_element_by_id(f"date-{self.line.id}").value, submitted_date)
            self.assertEqual(controls.get_element_by_id(f"note-{self.line.id}").value, note)
            self.assertNotIn(str(buyer_price), quote.text)
            self.assertNotIn(str(self.starting_prices[1]), quote.text)
            self.assertEqual(self._submit({**self._form(), **fields, f"note-{self.line.id}": "Updated carton note"}), 303)
            self.assertEqual(self.line.price_unit, buyer_price)
            self.assertEqual(self.line.date_planned, buyer_date)
            self.assertEqual(self._submit({**self._form(), **fields, f"price-{self.line.id}": "31.5"}), 303)
            self.assertEqual(self.line.price_unit, 31.5)

    def test_quote_equal_to_original_price_survives_supplier_price_recompute(self) -> None:
        self.env["product.supplierinfo"].create(
            {
                "partner_id": self.vendor.id,
                "product_tmpl_id": self.line.product_id.product_tmpl_id.id,
                "price": 49.50,
            }
        )
        original = self.line.price_unit
        with patch.object(type(self.order), "_vendor_quote_enabled", return_value=True):
            self.assertEqual(self._submit({**self._form(), f"price-{self.line.id}": str(original)}), 303)
        self.line.product_qty = 4
        self.assertEqual(self.line.price_unit, original)
        replacement = self.products[1]
        self.env["product.supplierinfo"].create(
            {
                "partner_id": self.vendor.id,
                "product_tmpl_id": replacement.product_tmpl_id.id,
                "price": 38.45,
            }
        )
        with Form(self.order) as order_form, order_form.order_line.edit(0) as line_form:
            line_form.product_id = replacement
        self.assertEqual(self.line.price_unit, 38.45)
        with patch.object(type(self.order), "_vendor_quote_enabled", return_value=True):
            response = self.url_open(self.quote_url)
        self.assertFalse(html.fromstring(response.content).get_element_by_id(f"price-{self.line.id}").value)
        self.assertNotIn(str(original), response.text)

    def test_vendor_chatter_shows_public_message_but_keeps_quote_history_internal(self) -> None:
        public_message = "SAMPLE public RFQ terms"
        quote_note = "SAMPLE internal vendor quote note"
        self.order.message_post(body=public_message, message_type="comment", subtype_xmlid="mail.mt_comment")
        with patch.object(type(self.order), "_vendor_quote_enabled", return_value=True):
            self.assertEqual(
                self._submit({**self._form(), f"price-{self.line.id}": "32.125", f"note-{self.line.id}": quote_note}), 303
            )
        response = self.url_open(
            "/mail/store",
            json=self.build_rpc_payload(
                {
                    "fetch_params": [
                        [
                            "/mail/chatter_fetch",
                            {
                                "thread_model": self.order._name,
                                "thread_id": self.order.id,
                                "access_params": {"token": self.token},
                            },
                        ]
                    ],
                }
            ),
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("result", response.json())
        self.assertIn(public_message, response.text)
        self.assertNotIn(quote_note, response.text)
        self.assertNotIn("32.125", response.text)

    @mute_logger("odoo.http")
    def test_refusals_leave_every_line_unchanged(self) -> None:
        with patch.object(type(self.order), "_vendor_quote_enabled", return_value=True):
            form = self._form()
            prices = self.order.order_line.mapped("price_unit")
            messages = self.order.message_ids
            field = f"price-{self.line.id}"
            foreign_field = f"price-{self.other_order.order_line[0].id}"
            invalid_forms = [
                (404, {"csrf_token": form["csrf_token"], field: "90"}),
                (404, {**form, "access_token": "invalid", field: "90"}),
                (400, {**form, field: "90", foreign_field: "13"}),
                (400, {**form, field: "90", f"price-{self.blank.id}": "-1"}),
                (400, {**form, field: "90", f"price-{self.blank.id}": "not a price"}),
                (400, {**form, field: "90", f"price-{self.blank.id}": "NaN"}),
                (400, {**form, field: "90", f"price-{self.blank.id}": "1e400"}),
                (400, {**form, field: "90", f"date-{self.line.id}": "not a date"}),
                (400, {**form, field: "90", "csrf_token": "invalid"}),
            ]
            for status, invalid_form in invalid_forms:
                with self.subTest(fields=list(invalid_form), status=status):
                    self.assertEqual(self._submit(invalid_form), status)
                    self.assertEqual(self.order.order_line.mapped("price_unit"), prices)
                    self.assertEqual(self.order.message_ids, messages)
                    self.assertFalse(self.order.activity_ids)
            self.assertEqual(self.other_order.order_line[0].price_unit, prices[0])

    def test_closed_orders_refuse_submissions(self) -> None:
        with patch.object(type(self.order), "_vendor_quote_enabled", return_value=True):
            vendor_price = "32.125"
            buyer_price = 83.637
            self.assertEqual(self._submit({**self._form(), f"price-{self.line.id}": vendor_price}), 303)
            self.line.price_unit = buyer_price
            form = self._form()
            for state in ("to approve", "purchase", "cancel"):
                with self.subTest(state=state):
                    self.order.state = state
                    self.assertEqual(self._submit({**form, f"price-{self.line.id}": "90"}), 409)
                    page = self.url_open(self.quote_url)
                    self.assertNotIn("vendor_quote_form", page.text)
                    self.assertNotIn(vendor_price, page.text)
                    if state != "purchase":
                        self.assertNotIn(str(buyer_price), page.text)
                    self.assertEqual(self.line.price_unit, buyer_price)

    def test_refuses_quote_after_requested_parts_change(self) -> None:
        with patch.object(type(self.order), "_vendor_quote_enabled", return_value=True):
            for values in ({"product_qty": 7}, {"name": "Revised sample quote adapter"}):
                with self.subTest(values=values):
                    form = self._form()
                    self.line.write(values)
                    price = self.line.price_unit
                    self.assertEqual(self._submit({**form, f"price-{self.line.id}": "90"}), 409)
                    self.assertEqual(self.line.price_unit, price)
            form = self._form()
            form[f"price-{self.blank.id}"] = "19.50"
            self.blank.unlink()
            self.assertEqual(self._submit(form), 409)
            self.assertEqual(self._submit({**self._form(), f"price-{self.line.id}": "90"}), 303)

    def test_prior_token_is_refused_after_vendor_changes(self) -> None:
        with patch.object(type(self.order), "_vendor_quote_enabled", return_value=True):
            form = self._form()
            previous_price = "38.375"
            previous_note = "Note for the original vendor only"
            self.assertEqual(
                self._submit({**form, f"price-{self.line.id}": previous_price, f"note-{self.line.id}": previous_note}), 303
            )
            old_form = self._form()
            new_vendor = self.env["res.partner"].create({"name": "Different sample supplier"})
            self.order.partner_id = new_vendor
            self.assertNotEqual(self.order._portal_ensure_token(), form["access_token"])
            self.assertEqual(self._submit({**old_form, f"price-{self.line.id}": "90"}), 404)
            replacement = self.url_open(self.order.get_portal_url())
            controls = html.fromstring(replacement.content)
            self.assertFalse(controls.get_element_by_id(f"price-{self.line.id}").value)
            self.assertNotIn(previous_price, replacement.text)
            self.assertNotIn(previous_note, replacement.text)

    def test_replacement_token_does_not_display_a_previous_link_submission(self) -> None:
        with patch.object(type(self.order), "_vendor_quote_enabled", return_value=True):
            previous_price = "28.625"
            self.assertEqual(self._submit({**self._form(), f"price-{self.line.id}": previous_price}), 303)
            self.order.access_token = False
            replacement = self.url_open(self.order.get_portal_url())
            self.assertEqual(replacement.status_code, 200)
            self.assertFalse(html.fromstring(replacement.content).get_element_by_id(f"price-{self.line.id}").value)
            self.assertNotIn(previous_price, replacement.text)

    def test_no_buyer_uses_purchase_manager(self) -> None:
        self.order.user_id = False
        with patch.object(type(self.order), "_vendor_quote_enabled", return_value=True):
            self.assertEqual(self._submit({**self._form(), f"price-{self.line.id}": "90"}), 303)
        buyer = self.order.activity_ids.user_id
        self.assertTrue(buyer.has_group("purchase.group_purchase_manager"))
        self.assertIn(self.order.company_id, buyer.company_ids)

    def test_disabled_addon_refuses_submission(self) -> None:
        with patch.object(type(self.order), "_vendor_quote_enabled", return_value=True):
            form = self._form()
        with patch.object(type(self.order), "_vendor_quote_enabled", return_value=False):
            self.assertEqual(self._submit({**form, f"price-{self.line.id}": "90"}), 404)
            self.assertNotIn("vendor_quote_form", self.url_open(self.quote_url).text)
