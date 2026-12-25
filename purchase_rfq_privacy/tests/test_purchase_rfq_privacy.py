from io import BytesIO
from typing import override
from urllib.parse import urlsplit

from lxml import html
from odoo import Command
from odoo.tests import HttpCase, tagged
from odoo.tools.pdf import PdfReader

SAMPLE_PRICE = "731.29"
SAMPLE_PART = "Sample adapter for RFQ"


@tagged("post_install", "-at_install")
class TestPurchaseRfqPrivacy(HttpCase):
    @classmethod
    @override
    def setUpClass(cls) -> None:
        super().setUpClass()
        vendor = cls.env["res.partner"].create({"name": "Sample RFQ vendor", "lang": "en_US"})
        product = cls.env["product.product"].create({"name": SAMPLE_PART})
        cls.order = cls.env["purchase.order"].create(
            {
                "partner_id": vendor.id,
                "order_line": [
                    Command.create(
                        {
                            "product_id": product.id,
                            "name": SAMPLE_PART,
                            "product_qty": 1,
                            "price_unit": float(SAMPLE_PRICE),
                            "tax_ids": [Command.clear()],
                        }
                    )
                ],
            }
        )

    def test_signed_out_vendor_documents_hide_prices_until_confirmation(self) -> None:
        self.authenticate(None, None)
        self.update_session_context(force_report_rendering=True)
        for state in ("draft", "sent", "to approve", "purchase"):
            with self.subTest(state=state):
                self.order.state = state
                self._check_vendor_documents(confirmed=state == "purchase")

    def _check_vendor_documents(self, *, confirmed: bool) -> None:
        page = self.url_open(self.order.get_portal_url())
        self.assertEqual(page.status_code, 200)
        self.assertIn(SAMPLE_PART, page.text)
        portal = html.fromstring(page.content)
        totals = portal.xpath("//h2[@data-id='total_amount']")
        self.assertEqual(bool(totals), confirmed)
        if confirmed:
            self.assertIn(SAMPLE_PRICE, totals[0].text_content())
        self.assertEqual("portal_connect_software_modal_btn" in page.text, confirmed)
        self.assertEqual("/download_edi?" in page.text, confirmed)

        pdf = self.url_open(self.order.get_portal_url(report_type="pdf"), timeout=30)
        self.assertEqual(pdf.status_code, 200)
        self.assertEqual(pdf.headers["Content-Type"], "application/pdf")
        reader = PdfReader(BytesIO(pdf.content))
        pdf_text = " ".join(page.extract_text() for page in reader.pages)
        self.assertIn(SAMPLE_PART, " ".join(pdf_text.split()))
        self.assertEqual(SAMPLE_PRICE in pdf_text, confirmed)

        export = self.url_open(self.order.get_portal_url(suffix="/download_edi"), allow_redirects=False)
        if confirmed:
            self.assertEqual(export.status_code, 200)
            self.assertIn("text/xml", export.headers["Content-Type"])
            self.assertEqual(len(reader.attachments), 1)
            filename = next(iter(reader.attachments))
            self.assertIn(filename, export.headers["Content-Disposition"])
            self.assertIn(SAMPLE_PRICE.encode(), reader.attachments[filename][0])
            self.assertIn(SAMPLE_PRICE, export.text)
        else:
            self.assertFalse(reader.attachments)
            self.assertTrue(export.is_redirect)
            self.assertEqual(urlsplit(export.headers["Location"]).path, "/my")
            self.assertNotIn(SAMPLE_PRICE, export.text)

    def test_quotation_pdf_has_no_embedded_order_export(self) -> None:
        report = self.env["ir.actions.report"].with_context(force_report_rendering=True)
        pdf, _ = report._render_qweb_pdf("purchase.report_purchase_quotation", self.order.ids)
        self.assertFalse(PdfReader(BytesIO(pdf)).attachments)
