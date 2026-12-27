# Repair Labor Timer

Install this addon in an Odoo 20 workspace whose base image supplies OCA
Repair Timesheet. Link each mechanic's login to an employee in the repair's
company.

On a confirmed repair, tap **Start Work** and **Stop Work** in the header.
Each mechanic can run one timer at a time. Starting work on another repair
stops the old timer at the same moment, including when that repair belongs
to a different company. The Labor tab shows the mechanic,
recorded time, and session status. Started At and Stopped At are available
from the column picker.

Sessions that cross midnight in the mechanic's time zone, run longer than
eight hours, or fail posting are held. A user with repair access and the
Timesheets Approver role can correct or discard a session on the repair.
Recorded time can be corrected, down to zero, but not discarded, so its
timesheet entry always stays.

Recorded work posts to the company's private Repair Labor project in Odoo
Timesheets. Payroll attendance uses its own records. Labor cost is visible
with Odoo HR access and stays blank if any posted entry has no cost.

## Use from another addon

Declare `repair_labor_timer` as a dependency. From a server-side workflow
running as the mechanic, call `repair._start_repair_labor()` and
`repair._stop_repair_labor()` on a single repair the mechanic can write.
Start returns the mechanic's session on that repair, reusing it if it is
already running. Stop returns the stopped session or an empty recordset if
the mechanic has no timer running on that repair. The returned sessions
use the caller's normal access rights.

When a workflow saves the session it started, pass that record to
`repair._stop_repair_labor(session=session)`. If that session has already
stopped, the call returns an empty recordset and leaves any newer timer
running, including a new timer on the same repair.

The Start Work button is limited to confirmed repairs. The server-side start
also supports drafts and other active repairs. Finished and cancelled
repairs cannot start a timer.
