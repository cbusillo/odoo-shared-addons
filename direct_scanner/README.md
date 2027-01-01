# Direct Scanner

Sends scans from a USB barcode scanner straight to Odoo through the browser's
[WebHID](https://developer.mozilla.org/en-US/docs/Web/API/WebHID_API), instead
of typing them. The scanner has to be in **HID POS** mode, which makers also
call "USB HID Bar Code Scanner". The scanner sends the label without typing it.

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

Use **Forget scanner** in the panel and confirm to remove this site's grant.
To grant access again, choose **Connect scanner**.

While a scanner is connected, Odoo picks its model from the scanner's USB vendor
and product ID, and the panel shows the codes that make it type like a keyboard
again. Each browser remembers the model chosen last, so the panel opens on it
next time.

With a scanner connected, **Test scan** waits up to 10 seconds for one scan and
says whether it arrived straight to Odoo. The test scan isn't used anywhere.
If nothing arrives, the scanner is probably typing like a keyboard.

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
  check each one, and keep one barcode per step. Codes use Code 128 with FNC3
  before the value by default. The bundled Voyager reread barcode uses trailing
  FNC3 to match Honeywell's guide.

| Model | USB IDs | Straight to Odoo | Like a keyboard |
| --- | --- | --- | --- |
| Honeywell Voyager 1472g ([guide](https://www.posnet.com.pl/files/products_download/385/vg147x-ug1.pdf), pages 14, 15, 78 and 79) | Honeywell's vendor ID `0c2e`; Honeywell doesn't publish the product ID | USB HID Bar Code Scanner, then choose Presentation Mode or trigger only | USB Keyboard (PC), then Manual Trigger - Normal |

For hands-free scanning on the Voyager 1472g, scan **Presentation Mode** and then
**Slow down repeat reads (1 second)**. This programs Honeywell's Long Reread
Delay (`DLYRRD1000`). In Presentation Mode the scanner waits at least one second
before reading the same barcode again. Different barcodes can still be read
in succession. Honeywell's factory default is Medium (750 ms).
[Honeywell guide, printed page 84](https://inquirecontent2.ingrammicro.com/User-Manual/1064630308.pdf#page=100)

If you want the trigger to control each scan instead, use **Presentation mode
off (trigger only)**.

## What happens to a scan

Odoo takes a scan only when it arrives whole, in the focused Odoo window, while
no window blocks the screen. Anything else is dropped and never replayed. A scan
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

A good scan is visible where it took effect, such as in a changed quantity
or field. The scanner gives its own good-read beep. Odoo uses its standard
warning when it can't use a scan. Honeywell devices that declare the command
report are asked to play their programmed error buzz on the scanner. Other
devices use the standard HID POS error beep when they support it.
When an Odoo tab is in front, it decides how to handle the scan and other
tabs for the same site stay silent. If no Odoo tab is focused, Odoo drops
the scan and sends one bad beep. When you return, one warning gives the
number of ignored scans and asks you to scan them again. Changing focus
mid-read drops an incomplete scan.

This coordination uses Web Locks within one browser profile and Odoo site.
Private windows, other browser profiles and other Odoo sites (including
separate previews) handle feedback independently. Without Web Locks, each
tab handles its own out-of-focus scans.

Expand **Last scans** below **Test scan** to see the last 10 results for this
window, newest first. This diagnostic list starts empty on reload.

When a scan offers records to open, the code and match text appear above a
vertical list of choices. Cancel dismisses the offer.

A direct scan never reaches Odoo's own barcode listener, so a scanned command code can't save or discard a form.

## Practice keyboard scans on previews

A product's sample fixtures can extend `direct.scanner._practice_labels()`.
Return an ordered list of dictionaries with a `name`, a `code`, and an
optional `group` heading. Keep names and codes synthetic. Signed-in staff
see **Practice scanner** when the list is present on a preview. Clicking a
label types it into the current screen and sends Enter.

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
when the handler can't use the code. A success message goes in the **Last
scans** diagnostic list. Return `NOTHING_CHANGED` (from
`@direct_scanner/direct_scanner_plugin`) when the handler took the code but
changed nothing. Odoo asks the worker to scan again unless the handler already
explained what to do. Anything else, including nothing, means the scan was used.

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

A many2one field takes a code while it is empty and has the cursor when its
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

### Honeywell firmware

Odoo asks Honeywell devices with the HID command channel for their firmware.
The panel shows **Firmware not checked yet** until the device replies. A base
reply identifies a separate handset to check. If it is asleep or out of range,
the panel shows **Scanner not checked yet**. The next scan after the first miss
can prompt another check.

The panel shows each responding device's serial and application firmware.
An exact USB model match supplies its own minimum firmware. A Voyager base
without an exact match uses the Voyager 1472g model. Odoo displays the firmware
of an unrecognized scanner without assigning it a minimum or a device record.

An outdated device turns the scanner button red while scanning stays available.
In **Settings → Barcode Scanners → Scanner Devices**, administrators can see the
last browser station and user, and the activity with the EZConfig steps. The
panel shows the installed version and the model minimum for each outdated device.
In developer mode, open **Settings → Technical → Activities → Activity Types → Scanner
firmware update** and set **Default User** or **Role**. The assignee needs access
to the scanner device record. Odoo falls back to a company administrator,
preferring one who has signed in. In Odoo's superuser mode, an administrator can
reassign the activity to another person who can see the device record.

Connecting the same device at another station updates its record. A later read
at or above the model minimum
closes the activity.

Set the minimum base and scanner firmware in **Scanner Models**. An empty
minimum and a version in a different format produce no warning. Use Windows
EZConfig for firmware updates.
The station code identifies a browser profile and appears in the scanner panel.
When a device moves between companies, a user with access to both companies can
update its record by connecting it in the receiving company.
