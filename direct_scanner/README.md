# Direct Scanner

Sends scans from a USB barcode scanner straight to Odoo through the browser's
[WebHID](https://developer.mozilla.org/en-US/docs/Web/API/WebHID_API), instead
of typing them. The scanner has to be in **HID POS** mode, which makers also
call "USB HID Bar Code Scanner". Nothing is typed into a field, and a scan made
while another app is in front does nothing, unless **Keep every scan** is on.

It works in Chrome and Edge on a computer, including the installed Odoo app.
Safari and Firefox on a computer show a short hint instead: use Chrome or Edge
for direct scanning; keyboard scanning still works. Scanners in keyboard mode
keep working everywhere as before.

## Turn it on

The setting is off by default. While it's off, Odoo shows no scanner button and
never asks the browser about devices. An administrator turns it on in
**Settings > General Settings > Barcode Scanners**.

In the same place, choose the company's **default** scanner model and any
**others** it uses. Each company has its own choice. **Scanner Models** there
lists every model; an administrator can add one without code.

Then, once on each computer and browser profile:

1. Click **Connect scanner** at the top right. The panel shows the setup codes
   for the company's default scanner. Scan them off the screen, in order. If
   the scanner is another model, choose it in the list first: the company's
   models come first, then every other model.
2. Click **Connect scanner** in the panel and choose the scanner.

The button changes to **Scanner connected**. Odoo reconnects by itself while
the browser still allows that scanner. The browser may ask again after a swap,
or after unplugging a scanner that reports no serial number.

While a scanner is connected, Odoo picks its model from the scanner's USB vendor
and product ID, and the panel shows the codes that make it type like a keyboard
again. Each browser remembers the model chosen last, so the panel opens on it
next time.

With a scanner connected, **Test scan** opens a test that stays open until
**Done**. It lists every scan that arrives straight to Odoo, every scan Odoo
refused and why, and any code the scanner typed like a keyboard, with a count
of how many arrived. It keeps listening while another window is in front and
while the scanner is unplugged and plugged back in. Nothing scanned during the
test is used, and a scan cut off by **Done** is dropped. If the scanner beeps
and nothing shows, it is typing like a keyboard or sending to another window.

When a scanner types a code like a keyboard while the setting is on, Odoo
notices from the typing speed and offers once per page to switch it, with the
setup codes on screen. While a dialog is open, the offer waits and appears once
the dialog closes, so it never covers the dialog's buttons. The typed code
still goes where it was typed. A desk that
switches modes on purpose can choose **Don't ask on this computer**.

**Print setup card** in the panel prints the chosen model's codes for both
modes, to keep at the desk. Administrators print it from the model under
**Scanner Models**, from the **Print** menu. An open panel keeps its codes until it's closed, so the list
doesn't change between one code and the next.

## Scanner models

Each model is a record with its name, USB vendor and product ID, whether it has
a HID POS mode, its setup codes and a sequence for its place in lists. The
models that ship with the addon are in `data/scanner_models.xml`; a database can
add its own under **Scanner Models**.

- **USB IDs** are four hexadecimal digits, as the scanner reports them in HID
  POS mode. A model with a vendor ID and no product ID matches every scanner
  from that maker, after any exact match.
- **A model without HID POS** shows no setup codes. It types like a keyboard and
  works in any field.
- **Setup codes** come from the maker's guide. Decode the guide's own barcode to
  check each one, and keep one barcode per step. Every code is drawn as Code 128
  with a leading FNC3, the mark that tells a scanner to program itself.

| Model | USB IDs | Straight to Odoo | Like a keyboard |
| --- | --- | --- | --- |
| Honeywell Voyager 1472g ([guide](https://www.posnet.com.pl/files/products_download/385/vg147x-ug1.pdf), pages 14, 15, 78 and 79) | Honeywell's vendor ID `0c2e`; Honeywell doesn't publish the product ID | USB HID Bar Code Scanner, then Presentation Mode | USB Keyboard (PC), then Manual Trigger - Normal |

## What happens to a scan

Odoo takes a scan only when it arrives whole, in the focused Odoo window, while
no window blocks the screen. Anything else is dropped and never replayed, unless
[Keep every scan](#keep-every-scan) is on. A scan
taken while an earlier one is still being handled waits its turn, then runs on
the screen that was open when it arrived.

1. An empty field with the cursor takes the code if the field takes scans and
   the code names a record for it. A field that already has a value is never
   replaced.
2. Otherwise the open screen gets it, if that screen takes scans.
3. If a dialog is open that takes no scans, Odoo asks to close it first.
4. Otherwise Odoo looks the code up and asks, for example, **Open shelf
   1G07C02?**, with a few related documents below it. Nothing opens until
   someone chooses. If several records match, Odoo lists them and opens none by
   itself.

The scanner panel lists the last 10 scans in this window, newest first, with
what happened to each: used on the screen, looked up and opened, unknown, or
refused and why. The list starts empty when the page reloads, unless
**Keep every scan** is on.

### Keep every scan

**Keep every scan**, in the same settings block, is off by default. When it is
on:

- Odoo takes every whole scan, even while another window or app is in front or
  Odoo is busy. Losing focus no longer cuts a scan off. Scans still run one at
  a time, in arrival order.
- A scan is meant for the screen that was open when its first part arrived. If
  the screen changed before it ended, or the screen closed while the scan
  waited its turn, Odoo holds it.
- A scan that arrives while Odoo is behind another window or busy goes to the
  open screen, which is told it arrived away. If no screen takes it, Odoo
  doesn't look it up or ask anything; it holds it. A dialog that takes no scans
  also holds it.
- Held scans wait under the scanner button, which shows how many there are.
  Staff choose **Use here** for one, **Use all, in order**, or **Dismiss**. A
  held scan is used only on that choice, on the screen open then, with every
  check run again.
- Each scan is saved on this computer, in its own browser database, with strict
  durability, as soon as it arrives. The good signal waits for that save. If
  the computer can't save it, Odoo sounds an error instead and the panel says
  so. After a reload, the user's scans come back; a scan that was still
  waiting is held, so it can't be lost or used twice. Another user on the same
  browser never sees them. The panel counts every scan kept, waiting, held,
  refused and dismissed. Odoo keeps the newest 200 for 7 days, and every held
  scan until staff use or dismiss it.

Each result also has a short sound and a colored edge around the screen: one
high beep and green for a scan that was used or opened, two low beeps and red
for one that was refused, unknown or failed. A question makes no sound. When
the scanner declares the USB point-of-sale beep controls (Sound Good Read Beep
and Sound Error Beep, as the Honeywell Voyager does), Odoo makes the scanner
beep the same way. Scanners that don't declare them are sent nothing.

Every accepted scan shows its code. A direct scan never reaches Odoo's own
barcode listener, so a scanned command code can't save or discard a form.

## Add a product's codes

Depend on `direct_scanner` and extend its lookup. Return every match, with the
noun staff use for it. `ScanMatch.for_record` opens the record's form. To open
anything else, such as a filtered list, pass `ScanMatch` an action. Put a short
list of other matches in `related` to offer them under the record. Searches run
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

A product chooses which forms, lists and fields take scans. Nothing in Odoo
takes one until a product's view or field asks for it.

A form or list with one clear place for a code gets its own view. Wrap the view
it extends with `withDirectScans` and a handler, register the result in the
`views` registry, and set that name as the view's `js_class`. Return `false`
when the handler can't use the code. Return a message to show it. Return
`NOTHING_CHANGED` (from `@direct_scanner/direct_scanner_plugin`) when it took
the code but changed nothing, for example because the record moved on; staff
then see no "Scanned" message. Anything else, including nothing, means the scan
was used.

```js
import { withDirectScans } from "@direct_scanner/screen_scans";
import { addOneToLines } from "@direct_scanner/scan_lines";
import { formView } from "@web/views/form/form_view";

registry.category("views").add(
    "my_purchase_order_form",
    withDirectScans(formView, async (scan) => {
        const part = await findPart(scan.code);
        return part ? addOneToLines(scan, { lines: "order_line", quantity: "product_qty", unit: "uom_id", part }) : false;
    })
);
```

```xml
<xpath expr="/form" position="attributes">
    <attribute name="js_class">my_purchase_order_form</attribute>
</xpath>
```

When the view already has a `js_class`, wrap that view instead, imported from
its module, for example `InventoryReportListView` from
`@stock/views/list/inventory_report_list_view`. Import it rather than reading it
from the registry: Odoo loads a module only after the modules it imports.

A screen's own step that must keep its place among scans, such as an Undo
button, runs through `scanner.inTurn(work)`: after every scan already
received, before any later one.

With **Keep every scan** on, `scan.isAway` is true for a scan that arrived
while Odoo was behind another window or busy. Use it only in ways that save and
open nothing. Return `HOLD_FOR_REVIEW` (from
`@direct_scanner/direct_scanner_plugin`) when the screen would have to save,
open or ask something to use it; staff then use it when they are back.

Scans that arrive while Odoo is still handling an earlier one wait their turn
and run in arrival order, each on the screen that was open when it arrived. A
scan already waiting when its scanner is unplugged still runs, because its code
was read in full.
`addOneToLines` adds 1 to the part's line or adds a line, asks when the part is
on several, and saves nothing. Name the line's `unit` field: a line in another
unit is left alone. When the view has no unit field, the line is taken to be in
the part's own unit, as Odoo shows it. `scan.root` is the record or list that was
open when the code arrived; check `scan.isStillOpen()` after each wait before
you change anything else.

### Instant line edits

`addOneToLines` with `isInstant: true` asks the server nothing for a part it
was given. It adds the piece to the form's tally at once and changes nothing on
the record, so a burst of scans shows without waiting for an onchange per scan.
The form gets the whole tally in one update when Odoo asks fields for their
changes: before it saves, discards, leaves the record or checks whether it
changed. Discarding the form drops the tally. Pass the part already found, for
example from a list of the operation's parts the screen read when it opened, so
a known code needs no request at all.

Show the tally with the lines field. Register `withScanTally` of the field's
widget, such as `x2ManyField` from `@web/views/fields/x2many/x2many_field`, and
set it as the lines field's `widget`. Under the lines it lists each part waiting
to be saved, such as **Keyboard +3 (8)** or **Screen +2 (new line)**, with
**Undo** for the last piece. Undo keeps its place among the scans.


widget is `direct_scanner_many2one`. For a field that already uses another
many2one widget, register `withScanFill` of that widget under a new name. The
widget's component must show Odoo's `Many2One`, or its own subclass of it,
under the name `Many2One` in its template. `withScanFill` refuses a widget with
no `Many2One` component:

```js
import { accountProductField } from "@account/components/account_product_field/account_product_field";
import { withScanFill } from "@direct_scanner/screen_scans";

registry.category("fields").add("my_scan_product", withScanFill(accountProductField));
```

Then override `_find_field_record(res_model, code)` and return that model's
record. The field's own domain still applies.

## Scanner formats

Odoo finds the code from the report layout the scanner declares, following the
[USB HID Point of Sale tables](https://www.usb.org/sites/default/files/pos1_03.pdf).
A first byte ahead of the standard fields is read as the code's length, which
is [Honeywell's layout](https://prod-edam.honeywell.com/content/dam/honeywell-edam/sps/siot/ja/products/barcode-scan-engines-modules-and-decoding-software/2d-barcode-scan-engines/common/documents/sps-siot-optical-sensing-usb-interfaces-app-note-usb-ciid-178783.pdf#page=15).
A report that doesn't fit its layout is refused, with a message to scan again.
Only a decoded barcode is a scan: its symbology identifier must name a barcode.
Anything else the scanner sends on that report, such as its reply to a beep or
to a scanned setup code (identifier `]Z`, data from no barcode), is ignored
without a sound, a beep or a line in the last scans.

Keep the scanner's batch mode off. Stored scans would otherwise arrive later,
on whatever screen is open by then.
