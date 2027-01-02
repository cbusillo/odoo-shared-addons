# Resend Inbound Mail

Hands mail received by [Resend](https://resend.com/docs/dashboard/receiving/introduction)
to Odoo's mail gateway. Odoo's aliases decide what each message creates or
updates. The add-on receives only; sending is unchanged.

## Setup

1. Give the product **its own Resend team**: the received-email list covers the
   whole team, so a database that shares one receives every other receiving
   domain's mail.
2. In Resend, add a subdomain, turn on **Receiving**, and publish the records
   shown there, including the MX record. Use a subdomain so existing mailboxes
   keep their mail.
3. Optional, so mail arrives at once: in Resend, add a webhook to
   `https://<odoo-host>/mail_resend_inbound/webhook` with only the
   `email.received` event, and copy its signing secret. The host must select one
   database without a login (a single database or a `dbfilter`).
4. Set the runtime environment variables. Neither is stored in the database.
   - `RESEND_INBOUND_API_KEY`
   - `RESEND_INBOUND_WEBHOOK_SECRET` (the `whsec_...` value), only for the webhook
5. In Odoo, add the subdomain as an alias domain and create the aliases.
6. Without a webhook, mail arrives when the catch-up runs. An administrator sets
   how often under **Settings → Technical → Scheduled Actions → Resend Inbound:
   Nightly Catch-Up**.

Odoo talks to Resend only when `PLATFORM_INSTANCE` is `prod`, the database is
not neutralized and the API key is set. Otherwise, no received email is fetched
or listed. The webhook answers 404 unless all of that holds and its secret is set.

### What the API key can do

Reading received mail needs a **Full access** key; a sending-only key is refused
([permissions](https://resend.com/docs/dashboard/api-keys/permissions)). A Full
access key can also create, read, change and delete anything in the Resend team,
send mail from any of its verified domains, and create further keys. Use a key
made only for this, and treat it as the account password.

## Bulk senders

Odoo ignores a sender who creates 20 records within 120 minutes. Add every
sender who mails in bursts under **Settings → Technical → Email → Mail Gateway
Allowed** before they start. A message ignored this way shows as **Not Accepted
by Odoo**; add the sender and press **Try Again**.

## What happens to a message

**Settings → Received Email** lists one row per message. Each row keeps the
original message.

| State | Meaning |
| --- | --- |
| Waiting | Not handed to Odoo yet, or a try failed and another is due |
| Done | Odoo created or updated the linked record |
| No Address | No alias matches any recipient |
| Not Accepted by Odoo | Odoo returned without a record: a duplicate, a loop, too many from one sender, a bounce report, or an alias that refuses the sender |
| Failed | Six tries failed; the waits between them are 5, 15, 45, 135 and 405 minutes |

**Try Again** works from the saved original and starts the job. Where this
database does not talk to Resend, it works for uploaded messages only.

A row that needs a person raises one activity on the company's contact, for the
administrator who signed in most recently. No further one is raised while an
administrator has it open; rows that fail meanwhile raise the next one once it
is done. Filter on **Needs Attention** to see them all. Override `_attention_users` to choose who is asked.

A message addressed to several aliases shows **Done** when at least one takes
it. Odoo bounces the refusal to the sender as usual.

The catch-up, nightly unless changed, lists what Resend received since its last
complete run, with a two-day overlap, and adds anything not yet saved. Its first
run takes everything Resend still holds. If it has not completed for three days,
it raises the same activity. A production database that has completed it before
does so even when the key has since gone missing. It also raises it after a gap
that long even once listing works again, and when a row has sat in **Waiting**
untouched for that long. However often it runs, it adds no second activity while
one is open. The system parameter `mail_resend_inbound.caught_up_to` holds when
the last complete run started, in UTC. Resend
[keeps received mail for a limited time](https://resend.com/docs/knowledge-base/account-quotas-and-limits),
and received mail counts toward the plan.

Rows are never deleted automatically, and a saved original is stored beside the
attachments Odoo copies onto the record.

## Trying it without Resend

An administrator creates a row, uploads a `.eml` file, saves and presses
**Process Now**. It goes through the same job as received mail. This also works
on a neutralized copy, where scheduled actions are off.

## Replies

A reply lands on the record whose message it names in `References` or
`In-Reply-To`. It needs no alias or catchall, only a `Reply-To` address on the
receiving subdomain. When it names several known messages, Odoo takes the newest.

Odoo accepts a reply from anyone who has such a message, including a stranger it
was forwarded to. A product that must refuse some senders overrides
`_hand_to_odoo` and returns `{"state": "rejected", "error": reason}` instead of
calling `super()`.

## Who sent it

The row shows the SPF, DKIM and DMARC results from the `authentication` field of
Resend's
[received-email API](https://resend.com/docs/api-reference/emails/retrieve-received-email).
Resend documents these as computed by the receiving server, so a sender cannot
write them. Do not read `Authentication-Results` headers from the original
message: a sender can add their own. Uploaded messages have no results.

The add-on refuses no sender. A product that needs that decides on these fields.
Forwarded mail needs its own rule, because the results describe the delivery
Resend saw:

- An automatic forward usually changes the sending server, so SPF no longer
  speaks for the author. DKIM keeps passing when the forwarder leaves the signed
  message unchanged.
- A forward composed by a person is a new message. The results describe that
  person's domain, not the original author.

Forwarded mail keeps the original address in `To`. Where an address Resend
received it for is one of this database's aliases, the add-on adds it as a
`Delivered-To` header, so the alias still matches. Other envelope addresses stay
on the row and are not passed to Odoo.

## Who can see it

Mail can hold private data, so only administrators read these rows and their
originals. A product gives one group access in its own addon:

```csv
id,name,model_id:id,group_id:id,operation,domain
access_received_email_claims,Received email for claims,mail_resend_inbound.model_mail_resend_inbound,my_addon.group_claims,ru,
```

and adds a menu item for `mail_resend_inbound.mail_resend_inbound_action` that
the group can see. The linked record keeps its own access rules. Update access
lets the group press **Try Again**, and also lets them change a stored row,
including its original, over RPC. Odoo then processes that content as received
mail, so give it only to trusted staff.
