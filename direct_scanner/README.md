# Direct Scanner

Sends scans from a USB barcode scanner straight to Odoo through the browser's
[WebHID](https://developer.mozilla.org/en-US/docs/Web/API/WebHID_API), instead
of typing them. The scanner has to be in **HID POS** mode, which makers also
call "USB HID Bar Code Scanner". Nothing is typed into a field, and a scan made
while another app is in front does nothing.

It works in Chrome and Edge on a computer, including the installed Odoo app.
Scanners in keyboard mode keep working everywhere as before.

## Turn it on

The setting is off by default. While it's off, Odoo shows no scanner button and
never asks the browser about devices. An administrator turns it on in
**Settings > General Settings > Barcode Scanners**.

Then, once on each computer and browser profile:

1. Put the scanner in HID POS mode with its maker's setup code.
2. Click **Connect scanner** at the top right and choose the scanner.

The button changes to **Scanner connected**. Odoo reconnects by itself while
the browser still allows that scanner. The browser may ask again after a swap,
or after unplugging a scanner that reports no serial number.

## What happens to a scan

Odoo takes a scan only when it arrives whole, in the focused Odoo window, while
no other scan is being handled. Anything else is dropped and never replayed.

1. The open screen gets it first, if that screen takes scans.
2. If a dialog is open that takes no scans, Odoo asks to close it first.
3. Otherwise Odoo looks the code up and asks, for example, **Open shelf
   1G07C02?** Nothing opens until someone clicks **Open**. If several records
   match, Odoo lists them and opens none by itself.

Every accepted scan shows its code. A direct scan never reaches Odoo's own
barcode listener, so a scanned command code can't save or discard a form.

## Add a product's codes

Depend on `direct_scanner` and extend its lookup. Return every match, with the
noun staff use for it. `ScanMatch.for_record` opens the record's form. To open
anything else, such as a filtered list, pass `ScanMatch` an action. Searches run
with the user's own access.

```python
from odoo import api, models
from odoo.addons.direct_scanner.models.direct_scanner import ScanMatch


class DirectScanner(models.AbstractModel):
    _inherit = "direct.scanner"

    @api.model
    def _find_matches(self, code: str) -> list[ScanMatch]:
        shelves = self.env["stock.location"].search([("barcode", "=", code)])
        return super()._find_matches(code) + [ScanMatch.for_record(self.env._("shelf %s", shelf.name), shelf) for shelf in shelves]
```

A screen that uses scans itself calls the hook with its element. Return `false`
to pass the code on to the lookup.

```js
import { useDirectScan } from "@direct_scanner/direct_scanner_plugin";

useDirectScan(this.input, (code) => this.submitScan(code));
```

A screen gets a scan only while its element is in the active window, so a
dialog's handler wins over the page behind it.

## Scanner formats

Odoo finds the code from the report layout the scanner declares, following the
[USB HID Point of Sale tables](https://www.usb.org/sites/default/files/pos1_03.pdf).
A first byte ahead of the standard fields is read as the code's length, which
is [Honeywell's layout](https://prod-edam.honeywell.com/content/dam/honeywell-edam/sps/siot/ja/products/barcode-scan-engines-modules-and-decoding-software/2d-barcode-scan-engines/common/documents/sps-siot-optical-sensing-usb-interfaces-app-note-usb-ciid-178783.pdf#page=15).
A report that doesn't fit its layout is refused, with a message to scan again.

Keep the scanner's batch mode off. Stored scans would otherwise arrive later,
on whatever screen is open by then.
