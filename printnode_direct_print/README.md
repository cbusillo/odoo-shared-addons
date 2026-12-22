# Personal printer routing

Each person chooses one printer for each physical paper size in **My Preferences → Printers**. **Find printers** explicitly refreshes the list of discovered
printers and says how many it found. Use **Add a line** to choose a paper size
and a printer, then save My Preferences. Edit the printer on a saved row. To
replace its paper size, remove the row and add a choice for the new size.
Opening settings does not contact PrintNode. Saved choices remain
visible when a printer is removed or disconnected. In a user's Access Rights,
a Settings administrator can set **Printers** to **Administrator**. People with
that privilege can view, add, and edit everyone's choices in **Printers →
Personal printers**. Settings administrators also have this access and can
delete a choice for someone else. Ordinary users can manage only their own choices.

Sizes come from native `report.paperformat` records, including named formats
such as Letter. The picker deduplicates equal sizes and names each choice by
its size first, for example "32 × 57 mm (Dymo Label Sheet)", so a size is
found by its dimensions whichever format's name it carries. Orientation does not create
another preference: sorted dimensions rounded to tenths of a millimeter form
the key. Custom native dimensions use the precision Odoo supports. Raw-label
addons declare their stock as a normal paperformat XML data record. Users never
type dimensions. To print somewhere else for a while, edit the choice in My Preferences → Printers and
restore the choice afterward; there is no temporary switch.

The selected paperformat is a native relation, so a referenced declaration cannot
be deleted. The stored physical key changes when the person chooses a size;
editing a report's declaration to another size requires choosing that new stock
in My Preferences → Printers rather than silently moving the old default.

### Printing dot for dot

Each discovered printer can hold its **Printer DPI** and a short list of
**Driver papers**, one per label stock it takes, under **Printers → Printer settings**.
Settings administrators edit them.
A driver paper is the printer driver's own paper name, such as `w162h288`:
its first number is the width across the printhead and its second the length
along the feed, so the name carries the driver's orientation. The list shows
that reading. PrintNode often reports neither sizes nor DPI for label drivers,
so a person enters both once per printer, and each person's printer choice
uses them. Rediscovery keeps them; a printer on a new PrintNode computer is a
new record and needs them again.

When a report prints to a printer with a DPI and a driver paper of the
report's size, it renders with `printnode_dpi` in its context so the report
can place barcodes on whole printer dots. The PDF is then placed unscaled on
the driver paper's exact page, turned a quarter turn when the label and the
paper run different ways, with its top-left corner on a whole dot. The job
asks for that paper with `fit_to_page=False`, and stops if the printer no
longer offers it. Settings follow the printer `_resolve_printer` picks and
skip reports that save their PDF as an attachment. Without them, and for
Download PDF, the PDF is unchanged.

## Integration

This branch targets **Odoo 20**. Consumers on Odoo 19 need a qualified compatible
pin or reviewed backport; installing shared main on 19 is not supported.

An administrator's existing deployment configuration supplies the
`printnode.api_key` system parameter. This addon does not own provisioning,
credentials, runtime configuration, or tenant release decisions. Never include
a key in source, tests, browser actions or evidence.

Opt a native QWeb PDF report into automatic printing with
`printnode_direct=True`. Its report action adds only the routing flag and report
ID. The native report handler preserves selected IDs, validated wizard data,
company context and the native close/onClose behavior. Reports without the flag
keep Odoo's ordinary download behavior. A failed direct print raises visibly;
it does not fall back to a download or open a printer dialog.

In the **Print** menu, select a direct report by name to print it, or use the
download icon (**Download PDF**) at the end of its row to save Odoo's PDF for
the same records.
Downloading needs no printer.

Server buttons and genuine save hooks use the same report entry point:

```python
report._prepare_report_print(record_ids, quantity=2)
```

The public `report.printnode_print(res_ids, data)` allows one copy and accepts
neither a printer nor a user ID. Before rendering it checks internal human
actor, report opt-in/type/groups, record access, current allowed companies and
report data. Rendering drops sudo and preserves record authorization. Context
active IDs/model are rebuilt from the authorized records. Nonempty wizard data
is refused by default: a tenant report overrides `_printnode_validate_data`
to validate its own exact options and any IDs in them, then returns that data.
This hook must not trust a caller's IDs, model or embedded context.

Nonempty validated data is a wizard request: it renders with no document IDs,
matching native Odoo. The opener's active IDs may belong to another model and
never become report records. The validator must authorize the targets contained
in the data. Record requests use explicit IDs for the report model; there is no
context fallback. Repeated explicit IDs retain native rendering behavior.

For tenant-rendered bytes and raw ZPL, authorized private Python code uses:

```python
env["printnode.routing"]._prepare_print(
    payload,
    stock_paperformat,
    content_type="raw",
    title="Product labels",
)
```

This private API does not render or authorize business records; the tenant
caller must do that as the signed-in person. It takes no actor or printer
argument. `sudo()` keeps the initiating uid; `with_user()` changes it. Cron,
public/portal and OdooBot actors are refused. Integrations must not impersonate
a person to print. Company switching does not change a person's destination.

Every path resolves through `_resolve_printer(paperformat)` using the environment
user and physical size. That is the only routing extension point. Later
location behavior can extend it without changing callers or preference keys.

## Submission and results

Preflight requires the chosen printer and computer to be online. PDF jobs select
the closest live driver paper within `PAPER_TOLERANCE_TENTHS_MM` on each sorted
dimension, preferring exact matches, and send `fit_to_page=False`. When a CUPS
paper has both dimensions missing, the matcher reads its size from the name:
a standard CUPS PPD name such as `w162h288` (in points, as Zebra's driver
uses) or the size field of a PWG media name such as `custom_label_4x2in`. Matching measured sizes take precedence.
Equally close papers of the same measurement source are ranked by whether their
across-feed and along-feed dimensions match the printed width and height within
tolerance, then by paper name.
Raw jobs skip PDF media capabilities/options; their template owns geometry and
embedded quantities.
PDF bytes cannot use raw transport. PDF copies use one job's `qty`; raw quantity
is always one, so embedded ZPL counts are not multiplied.

The synchronous result is `{"state": "prepared", "printer": "…"}`. It means
only that submission is prepared for after a successful database commit. It
never means sent or printed. Do not post a success toast or chatter message
from that return value. Configuration/rendering errors raise before commit in
a genuine save-and-print transaction. A save followed by a separate print RPC
has already saved: that caller must describe a print failure as a saved record
whose print failed, rather than as a failed save.

The native postcommit callback holds one in-memory batch with frozen payloads,
printers and quantities. Full rollback/retry clearing discards that attempt.
An opaque native bus row marks each prepared job. The callback reads surviving
marks in a fresh cursor, deletes them, and dispatches only those jobs. Savepoint
rollback, including import dry runs, removes its marks automatically. Marks
store no document, printer or title; unused marks use native bus cleanup.
HTTP onchange calls are refused; tenant private callers must
print only from saved-record actions or save hooks, never from onchange.
No callback retains the transaction's cursor. Submission uses bounded requests,
one total batch budget and short `expireAfter` delivery expiry. There is no
automatic retry. The `printnode-community` 0.3.0 API has `qty` but no request
timeout or expiry parameter; the small transport here uses PrintNode's
[documented REST contract](https://www.printnode.com/en/docs/api/curl#creating-print-jobs)
directly, without that client's extra discovery and job-read round trips.

Only a positive returned PrintNode job ID produces **Sent** in a native user
notification; that is provider acceptance, not proof of physical output. A
rejection or an exhausted budget reports known unsent jobs. Timeout, malformed
acceptance or unexpected delivery errors report unconfirmed jobs and tell the
person to check the printer before intentionally printing again. One summary
preserves mixed results. Submission and notification exceptions are logged and
contained so later native callbacks still run. Notification work uses a fresh
cursor with a statement timeout.

If committed-marker verification itself fails, the callback logs it and attempts
no print; the committed job set is unknown, so it makes no per-job outcome claim.
An absent Sent confirmation remains unconfirmed.

A process dying after commit can lose its in-memory batch or confirmation. An
absent Sent confirmation is unconfirmed, requiring an intentional check and
reprint. There is no unattended exactly-once guarantee, durable queue, history,
stored payload, cron dispatcher or recovery service.

## Adoption checks

Tenant adoption must replace earlier success-looking chatter/toasts, preserve
label content/quantities and trigger conditions, and test the real workflow on
its compatible Odoo version. Verify loaded stock, orientation, client PDF
engine/driver settings, barcode scanning and physical results separately.
Mocks and PDFs do not establish hardware or Client acceptance.
