# WorkHub

[Русская версия](README.ru.md)

Web application for order management, task assignment, submission review, earnings tracking, and payout recording.

![Order queue and selected order in WorkHub](docs/screenshots/admin-orders.png)

## Features

- Search and filter orders by status or category.
- Claim an available order or accept a time-limited offer.
- Submit results with comments and attachments. Review, request changes, approve in full or in part, and close accepted orders.
- Track earnings and signed adjustments, record payouts and export weekly PDF reports. Payouts are accounting records.
- Preview XLSX imports before saving orders. View an audit trail of operations.

## Workflow

1. An administrator creates an order or imports a workbook. Sheet names match active categories.
2. An executor claims an order and submits a result. The administrator reviews it and can request a revised submission.
3. Acceptance creates an accrual. An administrator records payment against an eligible positive ledger entry.
4. The weekly report shows accruals, adjustments and recorded payouts for the selected period.

## Implementation

- **Stack.** Python 3.12, FastAPI, Pydantic, SQLAlchemy 2, SQLite WAL, Alembic, Jinja2 and vanilla JavaScript. openpyxl reads XLSX, ReportLab generates PDF, Argon2id hashes passwords, and pytest checks the workflows.
- **Concurrency.** A conditional database update resolves competing claims. SQLite write transactions protect assignment, review and payment from concurrent changes.
- **Accounting.** Money is stored in integer cents. Approval and accrual commit together. Payout registration checks the unpaid entry and available balance in the same transaction, and reusing a paid entry returns the existing payment.
- **Access control.** The server checks session, role and resource ownership. Authenticated mutations require CSRF verification. Disabling an account or resetting its password revokes sessions.
- **Import and reports.** Imports validate the complete workbook before a single write transaction. Source and external ID identify repeat imports. The web and PDF reports share the weekly calculation.

## Requirements

Python 3.12, Windows PowerShell 5.1, a browser and access to a pip package index. PDF export requires a Unicode TrueType font.

## Install and run

Run from the repository root in Windows PowerShell 5.1.

~~~powershell
py -3.12 -m venv .venv
$py = '.\.venv\Scripts\python.exe'
& $py -m pip install -r requirements.txt
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\Start-WorkHub.ps1
~~~

Open [http://127.0.0.1:8011](http://127.0.0.1:8011). Initial setup applies migrations and creates two administrators, eighteen executors and seven categories in an isolated local database. The order queue and ledger start empty.

Open the local TSV at the path printed as **Generated account credentials**. Select admin01 or worker01. Use separate browser profiles to keep sessions independent. Keep the generated credential file on the local machine.

Use -PrepareOnly to initialize without starting the server. To select a fresh database, stop the server with Ctrl+C, run the launcher with -Reset, and enter RESET when asked. Prior data remains on disk.

~~~powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\Start-WorkHub.ps1 -Reset
~~~

## Settings

The launcher uses an isolated directory and the application defaults for the report time zone, offer lifetime and partial approval percentage. For a manually configured instance, set the relevant process variables, migrate its database and launch Uvicorn.

| Variable | Application default |
|---|---|
| WORKHUB_DATA | var. Stores the SQLite database, attachments and local credentials. |
| WORKHUB_REPORT_TZ | Europe/Moscow. Defines the boundaries of a reporting week. |
| WORKHUB_OFFER_SECONDS | 300. Sets the offer lifetime in seconds. |
| WORKHUB_PARTIAL_BPS | 5000. Sets the partial approval share in basis points. |
| WORKHUB_PDF_FONT | Automatic selection of a Unicode TrueType font. |

~~~powershell
$py = '.\.venv\Scripts\python.exe'
$env:WORKHUB_DATA = 'var/manual'
& $py -m alembic upgrade head
& $py -m app.cli seed --accounts-only --admins 2 --executors 18
& $py -m uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8000 --no-access-log
~~~

OpenAPI is available at /docs on the running instance. See the [environment example](.env.example).

## Sample data

In **Импорт Excel**, preview and save the [workbook with 21 synthetic orders](examples/sample-orders.xlsx). Attach the [sample text result](examples/sample-result.txt) to a submission. Other screens are shown in [executor workspace](docs/screenshots/executor-workspace.png), [review](docs/screenshots/review.png), [payouts](docs/screenshots/payouts.png), and [weekly reports](docs/screenshots/weekly-report.png).

## Tests

~~~powershell
$py = '.\.venv\Scripts\python.exe'
& $py -m pytest -q
~~~

Tests use temporary SQLite databases. Run `& $py -m alembic check` with WORKHUB_DATA set to an initialized test database to compare migrations with the models.

## Project structure

| Path | Responsibility |
|---|---|
| [app/main.py](app/main.py), [app/db.py](app/db.py) | Application setup, settings and transactions |
| [app/routers](app/routers/), [app/security.py](app/security.py) | HTTP endpoints, sessions and roles |
| [app/models.py](app/models.py), [app/schemas.py](app/schemas.py) | Persistence and input validation |
| [app/services](app/services/) | Order operations, imports, attachments and accounting |
| [app/templates](app/templates/), [app/static](app/static/) | Server templates and browser UI |
| [migrations](migrations/), [tests](tests/), [scripts](scripts/) | Schema, regression suite and local launcher |

Technical notes in Russian: [architecture](docs/ARCHITECTURE.md), [database](docs/DATABASE.md), [order states](docs/STATE_MACHINE.md), [accounting](docs/PAYMENTS.md), [security](docs/SECURITY.md), and [design system](docs/DESIGN_SYSTEM.md).

## Technical limits

The documented launcher binds to loopback. SQLite serializes writers, and queue search is designed for local volumes. Visible queues poll every ten seconds and pause while a dialog is open. Attachments are limited to 5 MB and validated as UTF-8 TXT, PNG or static PDF. The weekly balance change uses transactions in the selected week. The payout screen shows the outstanding payable balance. Some Starlette versions emit a TestClient/httpx deprecation warning during tests.
