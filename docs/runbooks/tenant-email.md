# Tenant important email

## Purpose and access

Company administrators configure SMTP in **Settings → Company settings → Email**. Organization daily work, configuration and access management are separate pages. Organization membership does not automatically grant company email administration.

Email permissions are ordinary catalog permissions with an explicit **ALL** scope:

| Permission | Allows |
| --- | --- |
| `email_settings:read` | Open Email and read safe saved settings |
| `email_settings:manage` | Save settings, replace/remove the sending credential; also requires Read |
| `email_settings:test` | Queue/read the actor's own saved-account test; also requires Read |

No default role receives these permissions. Assign them deliberately through Access and refresh the user's session. A role named Admin or HR is not an authorization substitute. New custom roles use the same permissions; they need no PostgreSQL login or column grants. Service SQL permissions belong to service accounts, independently of end-user roles.

## Configure a company

1. Open Email with Read and Manage. Enter SMTP host, sending-account email, sender email/name and a secure port: **465/TLS** or **587/STARTTLS**.
2. Select **Replace password** and enter the provider credential. Google accounts generally use an App Password where that facility is available; the provider may restrict it by account policy. Never paste a password into chat, a deployment manifest or a command argument.
3. Select the important categories. Keep delivery disabled until the reviewed runtime/key installation is complete.
4. Save. A blank replacement is rejected. **Keep saved password** sends no credential; changing host, port or account requires replacement/removal. **Remove password** disables email.
5. With Test permission, use **Test saved settings**. The recipient is always the saved sending-account mailbox; unsaved form edits are not used. A real provider test needs the separately authorized production action.
6. After checking the mailbox/provider policy, explicitly enable the selected categories. Only new eligible events after the activation/category cutoffs can be sent.

The response never contains passwords, ciphertext, nonces or key IDs. A version conflict keeps the draft: review it, then deliberately discard/reload before saving against the current version. Navigating away or losing permission discards the local credential draft.

## What is emailed

Only leave requests/decisions, actionable approval events/decisions, newly finalized payslips and missed punch-out alerts enter this channel. The [event coverage](tenant-email-event-coverage.md) identifies their actual writers. General announcements, celebrations, policy edits, draft payroll/export/import and prejoining webhooks do not become emails.

Existing in-app notifications and preferences remain unchanged. Missing mailboxes or disabled email do not create an HR delivery-warning feed. Eligibility and current recipient identity are checked again at dispatch. A queued event is not authority to read a mailbox or perform a business action. Links require normal sign-in and current permission.

## Runtime configuration and key publication

The public deployment manifest contains only `emailRuntimeEnabled` (default `false`), never SMTP credentials or encryption-key bytes. When true, the renderer adds:

- A read-only `/run/email/keyring.json` bind **only to shared-notification**, from `<appDir>/secrets/notification-email/keyring.json`.
- A read-only `/run/email/routes.json` containing fixed company UUIDs and private HTTPS origins. Seven domain origins use the existing per-company source certificates on ports 8460–8466. Only Employee exposes the mail recipient path. The Organization proxy separately allows the mail organization-policy path.
- `KABIPAY_EMAIL_WORKER_ENABLED=true`, `KABIPAY_EMAIL_KEYRING_FILE` and `KABIPAY_EMAIL_ROUTES_FILE`. No host port or public private-route exception is added.

The keyring is a protected, absolute-path file, bounded to 1 MiB. On Linux it must be a regular private file with no group/other permissions, readable by the Notification runtime UID. Installation is an explicit secret-publication step; the renderer does not generate or install keys. Use independently generated 32-byte keys for each tenant; never reuse profile, audit, JWT or backup keys.

Shape (placeholders only):

```json
{"version":1,"tenants":{"<company-uuid>":{"active_key_id":"email-v1","keys":{"email-v1":"<base64-of-independent-32-byte-key>"}}}}
```

Existing service signing keys and their explicit company allowlists authenticate the private requests. Keep the private CA mounted and verify the receiving roles' exact SQL profiles. Notification receives no general financial/profile directory read grant. Sender DNS resolves immediately before connection; every answer must be public and the selected address is pinned while the original hostname remains the TLS name. Plaintext SMTP and local/private destinations are refused.

Notification already uses the reviewed application egress network. This change does not install host firewall rules or prove external provider reachability. Review host/provider egress policy for the configured SMTP port without granting public access to private APIs.

## Delivery state and operational response

| State | Meaning / response |
| --- | --- |
| Pending / Claimed | No message body has crossed the durable submission fence. A stale preparation lease can safely return to Pending. |
| Submitting | The fence was committed before writing the body. Loss of acknowledgement or a crashed process becomes Uncertain. |
| Accepted | SMTP server accepted the message; this does not establish inbox delivery. |
| Skipped / Failed | A fixed reason records expiry/revocation/disabled configuration or a definite failure. No raw provider response is stored. |
| Uncertain | Do not resend automatically. Provider investigation and any deliberate new send are separate operator decisions. |

There are at most two active leases per company across worker processes, eight global processing slots, a 90-second preparation lease and bounded retries. `attempt_count` counts **completed known-safe retries**: initial attempt plus at most five retries, within 24 hours and event expiry. A settings change fences an older attempt; current authority/address are checked again before submission. One tenant's fault backs off without holding the global permit. A mail outage cannot fail application readiness.

Terminal records older than 30 days are removed in bounded 100-row passes. Live/new records cannot be removed through that retention path. Source inserts cannot forge a different domain/category inside their event JSON. Never reset an uncertain event, offset or submission fence to make a dashboard look healthy.

Each authenticated private lookup also removes at most 100 expired proof receipts for its company in the receiving transaction. The expiry index bounds candidate selection; existing replay guards continue to protect every unexpired receipt. This uses existing receipt DELETE rights and adds no lock-related UPDATE grant.

## Encryption-key rotation

Keep both old and new tenant keys in the protected keyring and set the new active ID before rotation. The tool accepts one explicitly selected company at a time. It never edits/removes keys and never authorizes old-key retirement.

`kabipay-email-key-rotation` defaults to preview. Supply a protected database-URL file, schema, exact database/tenant/version, old/new key IDs and protected keyring path. The URL/credential bytes are never arguments or output. Use the existing Notification login and private audit-key configuration. The tool verifies actual database, schema, runtime role and the singleton tenant binding. Review the preview; only add `--apply` under the separately approved production operation.

The protected database URL must use `sslmode=verify-full` and an absolute `sslrootcert` path. Duplicate, unknown or downgraded connection options are refused; client certificate/key options must be paired absolute paths. There is no plaintext-connection override in the operator CLI.

For each company, application is atomic: lock the selected settings row, decrypt using its old key, encrypt and reopen under the new key, increment the settings version and append the encrypted audit event in the same transaction. SMTP configuration, enablement/category cutoffs and existing intents are preserved. An already-target-key row is verified without rewriting it, so a reviewed resume cannot overwrite a later administrator edit.

Rotation refuses any active Claimed or Submitting delivery while holding the same settings-row lock used by claim acquisition. Wait for normal completion/recovery before applying; do not reset leases or submission state to force rotation.

Any uncertain apply result requires readback before another invocation. Retain both key IDs until **every** company ciphertext and required recovery copy is verified and the retention/recovery policy permits retirement. Do not interpret a successful single-company report as approval to delete the old global key file or backups.

## Local and production evidence

Local fixtures own a disposable loopback PostgreSQL cluster, verify its identity and run exact restricted service logins. Synthetic SMTP/TLS tests use owned endpoints or injected phases and do not send external email. The aggregate rehearsal script refuses production connection arguments and runs only the listed local fixtures.

Local component tests, browser rendering, external-provider acceptance and production acceptance are separate gates. See the [release review](../deployment/tenant-email-release-review.md). No production SQL, key publication, role assignment, service replacement or real email is authorized by this document.
