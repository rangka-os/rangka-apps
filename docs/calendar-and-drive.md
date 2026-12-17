# Google Calendar sync and drive export (modules calendar_sync and drive_export, rangka-connectors#25)

Two optional modules over connectors of rangka-connectors: `calendar_sync` keeps appointments (module appointments) and
one Google Calendar in step, and `drive_export` sends a file (a print PDF, a backup archive) to Google Drive or OneDrive.
demo-salon installs both; `tests/day_one_calendar_sync.py` covers them on that site and
`modules/drive_export/tests/kirim_ke_drive.rk` runs the upload flow in a sandbox (`rangka test`).

## calendar_sync

Setup: the site lists connector `google_calendar` (`config.rk connectors`), the owner pastes its OAuth keys and the
calendar id (README of the connector), and fills Pengaturan Google Calendar (`calendar_sync_setting`, one record).

| Where the change starts | What happens |
| --- | --- |
| An appointment is submitted in Rangka | `calendar_appointment_out` queues `google_calendar.create_event`: event id `rk` + sha256(name), title "customer: services", Jakarta start and end, `rangka_ref` = the appointment. A link row (`calendar_event_link`, origin `rangka`) |
| The appointment is cancelled in Rangka | `calendar_appointment_cancel` queues `update_event` with `status: cancelled` (Calendar deletes it), unless Calendar already deleted it |
| Calendar moves or deletes an event Rangka made | The booking does not change (Rangka checked its slot and may hold a deposit). Head office gets notice `calendar_change_review`, the link is `review`. The echo of Rangka's own writes says nothing |
| An event is made in Calendar | A draft appointment with `external_ref` `google_calendar:<id>`: the customer whose email is the first guest, else the setting's customer; a service appointment with the setting's service, staff and place when both a service and a staff member are set, else a reservation of the setting's table for the event's length. Without a customer, or without a service and staff member or a table: no draft, head office is told |
| Calendar moves or deletes that event | The draft moves, or is deleted (Sampah keeps it). Once submitted: a notice only. Its submit writes no second event; cancelling it in Rangka cancels the Calendar event |
| An all-day event | Skipped |

The inbound flow `calendar_event_in` runs on the connector's poll trigger `event_changed` (every 5 minutes, incremental
with a sync token); its idempotency key is event id + etag, so the poll's repeats run once.

The flows read the settings as `settings.calendar_sync_setting` (rangka-os contract 0112 §6); before the first save
that is the model's defaults (calendar `primary`, import on, no customer, service or table, so a new Calendar event
becomes no draft and head office is told).

### Upgrading

- To 1.0.1 (from 1.0.0): the flows read `settings.calendar_sync_setting` instead of finding the record by name. Same
  behaviour, no data change. Needs rangka-os main at abd6f336 or later, whose flows read `settings` at run time: on an
  older kernel the flows fail with "undeclared reference to 'settings'", which would refuse every appointment submit
  and cancel. Deploy the kernel first.

## drive_export

A `drive_upload` record (Kirim ke drive) holds the file (an attachment), the name, the drive (`google_drive` or
`onedrive`), the folder id and the document it came from. Saving it runs `drive_upload_send`, which waits for each
answer (rangka-os contract 0139):

- Google Drive: `upload_file` (raw body, up to 5 MB) then `update_file_metadata` (name, folder; a simple upload arrives
  untitled in My Drive).
- OneDrive or SharePoint: `upload_file` (raw body, up to 250 MB), named and placed in one call. Use it for backups.

The record ends `uploaded` with the drive's file id and link, or `failed` with the vendor's message and notice
`drive_upload_failed`. A record uploads once (Drive has no idempotency key); to send again, save a new one. The kernel
cannot render a print into an attachment inside a flow, nor read a backup archive as one (rangka-os contract 0083), so
the file is attached by a person: the PDF from Cetak, the archive from `rangka backup`.
