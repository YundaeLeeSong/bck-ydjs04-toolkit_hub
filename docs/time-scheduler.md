# Module 3 -- Time & Schedule Manager (`toolkit_hub.scheduler`)

The **Time & Schedule Manager** module manages student records, localized
session schedules across IANA timezones, RFC 5545 `.ics` calendar exports,
Server-to-Server Zoom OAuth v2 meeting creation, and responsive HTML progress
reports delivered via SMTP.

## Package Structure

| File (`src/toolkit_hub/`) | Responsibility |
| --- | --- |
| `scheduler/timezone.py` | Pure IANA timezone and US DST offset resolution (zero DB coupling) |
| `scheduler/token_catalog.py` | Declarative metadata catalog for Zoom and SMTP SQLite settings |
| `scheduler/repositories.py` | `TokenRepository`, `StudentRepository`, and `ScheduleRepository` |
| `scheduler/ics_builder.py` | `IcsCalendarBuilder` fluent RFC 5545 `.ics` serializer |
| `scheduler/zoom_client.py` | `ZoomOAuthClient` bearer-token cache and 401 refresh gateway |
| `scheduler/report_service.py` | `StudentReportBuilder` and `SmtpMailGateway` (SSL/STARTTLS) |
| `scheduler/service.py` | `SchedulerService` facade coordinating readiness and workflows |
| `scheduler/routes.py` | `scheduler_bp` Flask Blueprint for `/scheduler/*` and `/api/scheduler/*` |

## Security and Credential Hygiene

- **Zero hardcoded personal data** -- No personal Gmail address, full name,
  phone number, or real Zoom identifier exists anywhere in source code.
  `REPORT_SENDER_NAME` and `REPORT_SENDER_PHONE` default to empty optional
  settings in `TOKEN_METADATA_CATALOG`.
- **Dynamic OS username fallback** -- When `REPORT_SENDER_NAME` is blank,
  `StudentReportBuilder` resolves the sender display name dynamically from
  `toolkit_hub.config.get_os_username()`, derives two-letter monogram initials,
  and omits blank email or phone links cleanly.
- **SQLite credential readiness gates (`HTTP 428`)** -- Zoom and SMTP endpoints
  check `TokenRepository.get_readiness_status()` before external calls and
  return HTTP `428` with `prompt_setup: true` so the UI opens its guided setup
  modal instead of failing silently.
- **Automatic OAuth cache invalidation** -- Rotating or deleting
  `ZOOM_ACCOUNT_ID`, `ZOOM_CLIENT_ID`, or `ZOOM_CLIENT_SECRET` clears the
  cached `ZOOM_ACCESS_TOKEN`. `ZoomOAuthClient` also refreshes and retries once
  when Zoom returns HTTP `401`.

## Key Builders and Gateways

- **`IcsCalendarBuilder`** -- Emits CRLF-terminated RFC 5545 `VCALENDAR` output
  with deduplicated `VTIMEZONE` definitions (including US DST `RRULE` blocks)
  and local `DTSTART;TZID=...` timestamps rather than UTC `Z` stamps.
- **`StudentReportBuilder`** -- Compiles chronological session rows with Zoom
  join links, escapes HTML comment text, hides internal `is_paid` flags from
  outgoing reports, and renders a mobile-responsive HTML table.
- **`SmtpMailGateway`** -- Supports `SSL` (port 465) and `STARTTLS` (port 587)
  with MIME file attachments and injectable SMTP client classes for unit tests.

## REST API Contract

| Method | Endpoint | Behavior |
| --- | --- | --- |
| `GET` | `/scheduler`, `/scheduler/sessions` | Renders Schedules, ICS & Zoom page |
| `GET` | `/scheduler/students` | Renders Student Directory & Report page |
| `GET`, `POST`, `PUT` | `/api/scheduler/tokens` | Lists or persists Zoom/SMTP settings in SQLite |
| `GET` | `/api/scheduler/tokens/status` | Returns Zoom and SMTP readiness summary |
| `POST` | `/api/scheduler/tokens/reset` | Clears sensitive secrets while keeping trivial defaults |
| `DELETE` | `/api/scheduler/tokens/<id>` | Clears a catalog key or deletes a custom token |
| `GET`, `POST`, `PATCH`, `DELETE` | `/api/scheduler/students*` | Student CRUD and `/bulk` archive/unarchive/delete |
| `GET`, `POST`, `PATCH`, `DELETE` | `/api/scheduler/sessions*` | Schedule CRUD, `/bulk`, `/<id>/duplicate` (`+7d`) |
| `GET` | `/api/scheduler/ics` | Downloads RFC 5545 `tutor_schedule_local.ics` |
| `POST` | `/api/scheduler/sessions/<id>/zoom` | Creates Zoom meeting for one session (`428` if unconfigured) |
| `POST` | `/api/scheduler/zoom-sync` | Idempotently syncs pending sessions missing Zoom links |
| `POST` | `/api/scheduler/report-preview` | Builds live HTML preview plus SMTP readiness state |
| `POST` | `/api/scheduler/send-report` | Sends HTML report via SMTP (JSON or multipart attachments) |

## Automated Verification

Covered in [tests/unit/test_scheduler_module.py](../tests/unit/test_scheduler_module.py)
via `uv run pytest tests/unit/test_scheduler_module.py -v`.

---

[Return to README.md](../README.md)
