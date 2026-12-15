# SNS Workbench Integration

AI FinTrack is the source of truth for business, customer, invoice, and transaction data. SNS Workbench receives POSTed workflow event payloads and may report execution status through the callback. It must not be used to create, edit, or overwrite any FinTrack financial record.

The integration is opt-in (`SNS_ENABLED=false` by default). Missing workflow URLs or delivery failures are recorded in the integration event history and do not roll back a committed transaction.

## Connection setup

1. Apply the Alembic migration from `backend/` with `alembic upgrade head` to create the event and invoice tables.
2. Configure the environment variables below in the backend deployment secret/configuration store. Never commit actual credentials or copy them into workflow logs.
3. Obtain the actual per-workflow webhook URLs, authentication requirements, response contract, and callback contract from the SNS Workbench workspace owner and verify every item in the checklist before enabling production delivery.
4. Configure each desired `SNS_WF_*_URL`. URLs may be absolute. If `SNS_BASE_URL` is set, a relative workflow URL is joined to it.
5. Configure `SNS_API_KEY`, `SNS_AUTH_HEADER_NAME`, and `SNS_AUTH_SCHEME` only as confirmed by SNS Workbench.
6. Set `SNS_CALLBACK_SECRET` to a separate high-entropy secret and configure the SNS callback to send it in `SNS_CALLBACK_SECRET_HEADER`.
7. Set `SNS_ENABLED=true` only after a test workflow has been verified.

No undocumented health endpoint is called. `GET /api/v1/integrations/sns/status` reports configuration only and labels itself `configuration_only`; it is not evidence that SNS Workbench is reachable.

## Authentication and configuration

The outbound client sends JSON with HTTP POST. When `SNS_API_KEY` is non-empty, it sends the configured authentication header with the configured scheme and key. Request/response logs contain event IDs, workflow names, attempt/status, and safe error-class metadata; payloads, response bodies, URLs, and credentials are not logged. HTTP 5xx and network/timeout failures use exponential backoff; HTTP 4xx is not retried.

All authenticated SNS management and trigger APIs use the current user's business scope. The unauthenticated callback is protected by the configured shared-secret header and constant-time secret comparison. It can update only the matching `integration_events` row. Unknown event IDs are rejected.

## Workflow trigger setup

The webhook URL for each workflow is independently configurable. SNS Workbench should be configured to accept the JSON payload for that workflow. FinTrack does not assume SNS-specific endpoint paths, callback formats, or response contents.

| Workflow | Environment variable | FinTrack event type | Initiation |
|---|---|---|---|
| Transaction automation | `SNS_WF_TRANSACTION_URL` | `transaction.created` | Queued after a transaction create commit |
| Payment reminder | `SNS_WF_PAYMENT_REMINDER_URL` | `payment.overdue` | Daily overdue check or manual reminder |
| Daily financial summary | `SNS_WF_DAILY_SUMMARY_URL` | `summary.daily` | `POST /api/v1/integrations/sns/daily-summary` |
| Monthly financial report | `SNS_WF_MONTHLY_REPORT_URL` | `report.monthly` | `POST /api/v1/integrations/sns/monthly-report` |
| Unusual expense alert | `SNS_WF_EXPENSE_ALERT_URL` | `expense.anomaly` | Queued after an expense/purchase commit when a rule matches |

`POST /api/v1/integrations/sns/payment-reminders/check` checks a business's overdue invoices and queues reminders. A deployment's existing trusted scheduler may call this authenticated endpoint; this integration does not install or run a scheduler. `POST /api/v1/integrations/sns/invoices/{invoice_id}/remind` sends a manual reminder. Both calls generate payloads by re-reading the invoice, customer, and business from the database.

Invoices are business-scoped records at `POST /api/v1/invoices` and `GET /api/v1/invoices`. An invoice contains a customer, positive amount due, and due date. It is considered overdue when `due_date` is before the check date and `amount_due` is positive. This minimal invoice surface does not manage payment settlement; other financial workflows must update verified invoice data.

## Payload schemas

Payloads are assembled from committed database records. Amounts are decimal values encoded as JSON decimal strings to avoid binary floating-point rounding.

**Transaction (`transaction.created`)**

```json
{
  "event_type": "transaction.created",
  "business_id": 12,
  "transaction_id": 804,
  "transaction_type": "expense",
  "amount": "1250.00",
  "category": "Inventory",
  "transaction_date": "2026-12-15",
  "currency": "INR"
}
```

**Payment reminder (`payment.overdue`)**

```json
{
  "event_type": "payment.overdue",
  "business_id": 12,
  "customer_id": 37,
  "invoice_id": 61,
  "amount_due": "3200.00",
  "due_date": "2026-12-10",
  "days_overdue": 5,
  "currency": "INR"
}
```

**Daily summary (`summary.daily`)**

Contains `business_id`, `date`, `revenue`, `expenses`, `profit`, `outstanding_payments`, and `currency`; totals use the existing FinTrack financial summary logic over database transactions.

**Monthly report (`report.monthly`)**

Contains `business_id`, `year`, `month`, `revenue`, `expenses`, `profit`, `category_breakdown`, `currency`, and `report_request` (`generate_or_distribute`). Category keys are prefixed as `income:<category>` or `expense:<category>`. Totals and category amounts come from that business's transactions for the requested month.

**Expense alert (`expense.anomaly`)**

Contains `business_id`, `transaction_id`, `amount`, `category`, `transaction_date`, `currency`, and `rule_matched`. A matching statistical rule also includes `category_mean`, `category_stddev`, and `category_limit`. Expense and purchase transactions are compared with prior records in the same business/category; the statistical test uses population standard deviation. An alert is created when amount strictly exceeds the configured absolute threshold or the category mean plus configured standard-deviation multiplier.

The endpoint accepts callback JSON through an environment-configured root path and field names. The normalized callback fields are `event_id`, `status` (`completed` or `failed`), optional `execution_reference`, optional `result_summary`, and optional `error`. For callback correlation, configure `SNS_CALLBACK_EVENT_ID_OUTBOUND_FIELD` to the verified event-ID property the SNS workflow will copy from the trigger request into its callback; when unset, no integration-event ID is added to the trigger payload. Only `status`, execution reference, result summary, error, and completion timestamp are changed on the event row.

## Backend event mapping and APIs

| Method and path | Purpose |
|---|---|
| `GET /api/v1/integrations/sns/workflows` | Configured workflow names and whether each URL is present |
| `GET /api/v1/integrations/sns/status` | Explicit configuration-only status |
| `GET /api/v1/integrations/sns/events?workflow=&status=&limit=&offset=` | Business-scoped, paginated history |
| `GET /api/v1/integrations/sns/activity?limit=` | Business-scoped recent event activity |
| `POST /api/v1/integrations/sns/events/{id}/retry` | Retry a failed SNS event using the same event row and idempotency key |
| `POST /api/v1/integrations/sns/callback` | Secret-protected SNS completion/failure callback |
| `POST /api/v1/integrations/sns/invoices/{invoice_id}/remind` | Manual reminder |
| `POST /api/v1/integrations/sns/payment-reminders/check` | Run an overdue-invoice check for the authenticated business |
| `POST /api/v1/integrations/sns/daily-summary` | Request a date-specific daily summary |
| `POST /api/v1/integrations/sns/monthly-report?year=&month=` | Request a monthly report |

The event table stores a UUID, business, workflow, event type, payload, status (`pending`, `triggered`, `completed`, `failed`), execution reference, result summary, safe error message, unique idempotency key, attempt count, and timestamps. Duplicate triggers return the existing event and make no second workflow call. Transaction calls are queued only after the financial transaction commit. The callback never writes to transactions, invoices, or any other financial table.

The older `/api/v1/integrations/events` endpoints remain for compatibility, but those manually submitted events are not dispatched as SNS workflows.

## Environment variable table

| Variable | Default | Description |
|---|---:|---|
| `SNS_ENABLED` | `false` | Master opt-in switch |
| `SNS_BASE_URL` | empty | Optional base used to resolve relative workflow URLs |
| `SNS_API_KEY` | empty | Secret sent only in the configured outbound auth header |
| `SNS_AUTH_HEADER_NAME` | `Authorization` | Outbound authentication header name |
| `SNS_AUTH_SCHEME` | `Bearer` | Outbound auth scheme; empty means send the key without a scheme |
| `SNS_CALLBACK_SECRET` | empty | Shared secret required for callback requests |
| `SNS_CALLBACK_SECRET_HEADER` | `X-SNS-Callback-Secret` | Header carrying the callback secret |
| `SNS_TIMEOUT_SECONDS` | `10` | Per-attempt HTTP timeout |
| `SNS_MAX_RETRIES` | `2` | Retries after network/timeout and HTTP 5xx errors |
| `SNS_WF_TRANSACTION_URL` | empty | Transaction workflow webhook URL |
| `SNS_WF_PAYMENT_REMINDER_URL` | empty | Payment reminder workflow webhook URL |
| `SNS_WF_DAILY_SUMMARY_URL` | empty | Daily summary workflow webhook URL |
| `SNS_WF_MONTHLY_REPORT_URL` | empty | Monthly report workflow webhook URL |
| `SNS_WF_EXPENSE_ALERT_URL` | empty | Expense alert workflow webhook URL |
| `SNS_RESPONSE_ROOT_FIELD` | empty | Optional dotted path to the response object containing the reference |
| `SNS_RESPONSE_EXECUTION_REFERENCE_FIELD` | `execution_reference` | Dotted path to execution reference in the response object |
| `SNS_CALLBACK_BODY_PATH` | empty | Optional dotted path to the callback object |
| `SNS_CALLBACK_EVENT_ID_OUTBOUND_FIELD` | empty | Optional trigger-payload field carrying the FinTrack event UUID for callback correlation |
| `SNS_CALLBACK_EVENT_ID_FIELD` | `event_id` | Callback field containing the integration event UUID |
| `SNS_CALLBACK_STATUS_FIELD` | `status` | Callback field containing terminal status |
| `SNS_CALLBACK_EXECUTION_REFERENCE_FIELD` | `execution_reference` | Callback execution-reference field |
| `SNS_CALLBACK_RESULT_SUMMARY_FIELD` | `result_summary` | Callback result-summary field |
| `SNS_CALLBACK_ERROR_FIELD` | `error` | Callback error field |
| `SNS_CALLBACK_COMPLETED_VALUE` | `completed` | Callback status value mapped to completed |
| `SNS_CALLBACK_FAILED_VALUE` | `failed` | Callback status value mapped to failed |
| `SNS_EXPENSE_THRESHOLD_AMOUNT` | `100000` | Absolute expense threshold in the business's currency |
| `SNS_EXPENSE_STDDEV_MULTIPLIER` | `3` | Multiplier applied to category standard deviation |

The following configuration values are individually **UNVERIFIED** — `# UNVERIFIED: confirm against SNS Workbench docs` — and must be checked before use: `SNS_AUTH_HEADER_NAME`, `SNS_AUTH_SCHEME`, `SNS_CALLBACK_SECRET_HEADER`, all five `SNS_WF_*_URL` values, `SNS_RESPONSE_ROOT_FIELD`, `SNS_RESPONSE_EXECUTION_REFERENCE_FIELD`, `SNS_CALLBACK_BODY_PATH`, `SNS_CALLBACK_EVENT_ID_OUTBOUND_FIELD`, `SNS_CALLBACK_EVENT_ID_FIELD`, `SNS_CALLBACK_STATUS_FIELD`, `SNS_CALLBACK_EXECUTION_REFERENCE_FIELD`, `SNS_CALLBACK_RESULT_SUMMARY_FIELD`, `SNS_CALLBACK_ERROR_FIELD`, `SNS_CALLBACK_COMPLETED_VALUE`, and `SNS_CALLBACK_FAILED_VALUE`.

An example with empty secret/URL values is in `backend/.env.example`. Copy it to the backend `.env` and fill secrets using a local secrets-safe method.

## Testing

Run backend tests from `backend/`:

```powershell
python -m pytest
```

SNS HTTP tests use `httpx.MockTransport`; they do not call the real SNS Workbench. After configuration, verify each actual workflow with non-production test data and verify callbacks before enabling production automation.

## Error handling and retry

Delivery is done in a FastAPI background task after the financial database commit. HTTP 4xx responses are recorded as failures without retry. Network errors, timeouts, and HTTP 5xx responses are retried with exponential backoff up to `SNS_MAX_RETRIES`; a final failure stores a redacted error description and completion time. Retry API calls reset and reuse the failed event row, same UUID, payload, and idempotency key. A retried or duplicate event does not create a new ledger entry. Successful HTTP acceptance marks the event `triggered`; the callback later marks it `completed` or `failed`.

## Verification checklist

Every item below is **UNVERIFIED** until confirmed against the real SNS Workbench documentation and a test workspace:

- [ ] Each workflow's trigger URL and whether it is absolute or relative (`SNS_WF_*_URL`, optional `SNS_BASE_URL`).
- [ ] Whether the integration expects the configured outbound authentication header name and scheme, and how the API key should be formatted.
- [ ] The actual transaction, payment reminder, daily summary, monthly report, and expense-alert input field names/types and any required envelope.
- [ ] The outbound event-ID correlation property (`SNS_CALLBACK_EVENT_ID_OUTBOUND_FIELD`) that the SNS workflow can copy into its callback.
- [ ] The successful HTTP status behavior and response JSON shape, including `SNS_RESPONSE_ROOT_FIELD`.
- [ ] The execution-reference field name/path (`SNS_RESPONSE_EXECUTION_REFERENCE_FIELD`) and whether it is present in the trigger response.
- [ ] Whether a completion callback is supported, its URL registration procedure, and callback shared-secret header name.
- [ ] Callback body root/envelope and field names (`SNS_CALLBACK_BODY_PATH` and `SNS_CALLBACK_*_FIELD`).
- [ ] Callback status values and whether they indicate terminal completed/failed states (`SNS_CALLBACK_COMPLETED_VALUE`, `SNS_CALLBACK_FAILED_VALUE`).
- [ ] Whether `result_summary` and `error` callback fields are available and their limits/semantics.
- [ ] That SNS workflows only automate/report these verified payloads and do not modify FinTrack transactions, invoices, or other financial records.
- [ ] Any SNS rate limits, delivery time limits, and platform retry/duplicate-delivery behavior that affect production configuration.
