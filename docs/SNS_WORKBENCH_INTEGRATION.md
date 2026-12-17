# SNS Agent Workbench Integration

FinTrack remains the source of truth for businesses, financial transactions, contacts, invoices, and integration history. The Workbench HTTP Request node must not bypass FinTrack validation or write directly to MongoDB.

The repository does not contain SNS Agent Workbench API documentation or a verified workspace contract. This guide documents the standard HTTP request FinTrack accepts and the existing configurable generic outbound webhook. Confirm platform-specific node settings, credentials, and callback support in the actual Workbench workspace before enabling them.

## Workbench HTTP Request node: create a transaction

Place an HTTP Request node after Workbench's transaction validation step:

| Setting | Value |
|---|---|
| Method | `POST` |
| URL | `https://<fintrack-api-host>/api/v1/transactions` |
| Content type | `application/json` |
| Authorization | `Bearer <FinTrack JWT>` |
| Idempotency | `Idempotency-Key: <unique validated event ID>` (recommended) |

Store the JWT in the Workbench's server-side credential/secret store. Do not put the JWT, MongoDB URI, SNS key, or callback secret in React code or a `VITE_*` setting. The token must belong to a FinTrack user authorized for the business being sent.

Request body:

```json
{
  "businessId": "BUS<business-key-from-auth-me>",
  "transaction": {
    "amountPaise": 150000,
    "description": "Daily product sales",
    "paymentMethod": "cash",
    "type": "income",
    "transactionDate": "2026-12-16",
    "category": "Sales"
  }
}
```

`businessId` must match the authenticated user's workspace. `amountPaise` must be a positive JSON integer (150000 is ₹1,500.00). The new contract accepts `income`, `expense`, or `purchase`; the date must be ISO `YYYY-MM-DD`; and category must be non-empty. A successful response contains the MongoDB ObjectId in `id`, `businessId`, and `amountPaise`. An identical retry with the same idempotency key returns the existing transaction; using that key for different transaction data returns HTTP 409.

FinTrack also supports the existing flat snake_case request used by the React UI, including the legacy `sale`, `customer_payment`, and `supplier_payment` types. New Workbench workflows should use the nested paise contract.

## Read transactions

The Workbench can use a separate authenticated HTTP Request node to retrieve business-scoped data:

```text
GET /api/v1/transactions?businessId=BUS...&type=income&category=Sales&startDate=2026-12-01&endDate=2026-12-31
Authorization: Bearer <FinTrack JWT>
```

Supported filters include `businessId`, `type`, `category`, `startDate`, `endDate`, and the existing `search`, `limit`, and `offset`. Requests for a `businessId` other than the authenticated user's are rejected with HTTP 403. The API also retains `start` and `end` date filters for existing callers.

## Optional outbound workflow notifications

FinTrack can send a post-commit transaction analysis event to a configured Workbench webhook. This is separate from the Workbench HTTP Request node that creates a transaction:

1. Workbench validates and sends the transaction to `POST /api/v1/transactions`.
2. FastAPI validates authorization and fields, then saves the integer-paise transaction to MongoDB.
3. After the write commits, FastAPI creates a business-scoped integration event.
4. If `SNS_ENABLED=true` and `SNS_WF_TRANSACTION_URL` is configured, FastAPI sends a validated JSON payload with retries.
5. Delivery and retry outcomes are available from the FinTrack SNS event/activity APIs.

Do not configure the outbound notification workflow to call the transaction-create endpoint for the same event. That can create duplicate transactions or a workflow loop. Use an HTTP Request node calling the transaction API only when Workbench is the source initiating the transaction.

Configure outbound variables in backend `.env` or the deployment secret store:

```dotenv
SNS_ENABLED=false
SNS_WF_TRANSACTION_URL=
SNS_API_KEY=
SNS_AUTH_HEADER_NAME=Authorization
SNS_AUTH_SCHEME=Bearer
SNS_TIMEOUT_SECONDS=10
SNS_MAX_RETRIES=2
```

Use the platform's actual webhook URL and authentication format; the defaults are generic placeholders, not verified SNS Agent Workbench capabilities. Never put these values in frontend code. The optional `SNS_CALLBACK_*` settings support a shared-secret callback only when the Workbench workspace has been configured to send the documented callback body and header. No callback route, status, response shape, or health-check behavior should be assumed without verifying that workspace.

### Example outbound payload

Payload amounts are derived from persisted integer paise and converted to rupee decimal strings for financial analysis:

```json
{
  "event_type": "transaction.created",
  "business_id": "BUS<business-key>",
  "transaction_id": "<mongodb-object-id>",
  "transaction_type": "income",
  "amount": "1500.00",
  "category": "Sales",
  "transaction_date": "2026-12-16",
  "currency": "INR"
}
```

Webhook payloads are validated against the event-specific Pydantic schema before sending. The outbound request includes an `Idempotency-Key` header derived from the persisted event. The notification event has a separate MongoDB record and never changes the financial transaction.

## Integration status and logs

Authenticated API routes:

| Method and path | Purpose |
|---|---|
| `GET /api/v1/integrations/sns/workflows` | Configured workflow names and whether URLs are present |
| `GET /api/v1/integrations/sns/status` | Configuration only; does not make an undocumented SNS health request |
| `GET /api/v1/integrations/sns/events?workflow=&status=&limit=&offset=` | Business-scoped, paginated workflow history |
| `GET /api/v1/integrations/sns/activity?limit=` | Recent business-scoped workflow events |
| `POST /api/v1/integrations/sns/events/{id}/retry` | Retry a failed SNS event using the same event and idempotency key |
| `POST /api/v1/integrations/sns/daily-summary` | Queue a transaction-derived daily summary |
| `POST /api/v1/integrations/sns/weekly-summary` | Queue a transaction-derived 7-day summary |
| `POST /api/v1/integrations/sns/monthly-report?year=&month=` | Queue and store a transaction-derived monthly report |
| `POST /api/v1/integrations/sns/payment-reminders/check` | Check overdue business invoices |
| `POST /api/v1/integrations/sns/callback` | Shared-secret callback, only if configured and supported by Workbench |

The event record stores `businessId`, event type, validated payload, status (`pending`, `triggered`, `completed`, `failed`), execution reference, attempt count, error/result metadata, idempotency key, and timestamps. HTTP 4xx responses are not retried; network errors, timeouts, and 5xx responses use bounded exponential retries. A workflow failure is logged and does not roll back an already committed transaction.

Daily, weekly, and monthly trigger endpoints are authenticated manual triggers. Configure scheduling in Workbench only if its actual scheduler supports calling the documented API with a valid authorized credential. FinTrack does not claim that a scheduler or automatic callback is enabled merely because webhook URLs are configured.

## MongoDB collections and transaction storage

The API uses `MONGODB_URI` and `MONGODB_DATABASE` from the backend environment. It creates indexes for user emails, business identifiers, transaction business/date/type/category queries, contacts, invoices, payments, categories, audit history, reports, and integration event idempotency.

MongoDB stores transaction amounts only as integer `amountPaise`; it does not persist a second floating-point rupee amount. Existing dashboard and API output derives rupee `amount` values from paise for compatibility. Transactions include business references, timestamps, and an embedded history of create/update snapshots. The API uses a MongoDB session transaction for transaction-plus-audit writes when the server supports sessions/transactions; standalone local Mongo falls back to atomic single-document writes.

## Verification checklist

- [ ] Confirm Workbench can reach the deployed FastAPI HTTPS URL.
- [ ] Confirm the Workbench HTTP Request node sends a valid FinTrack bearer token from protected credentials.
- [ ] Confirm the business key belongs to that token's user.
- [ ] Verify `amountPaise` is an integer and the type/date/category pass backend validation.
- [ ] Send the same `Idempotency-Key` twice and verify the same transaction ID is returned only once.
- [ ] Check the transaction and audit record in MongoDB Atlas and compare collection counts before/after import.
- [ ] If outbound workflow is enabled, verify its actual URL, auth header, event payload, idempotency handling, and execution log in Workbench.
- [ ] Verify any callback contract, header, terminal statuses, and response shape before configuring callback secrets.
- [ ] Do not remove the legacy MySQL/Alembic files or database backup until login, transaction retrieval, financial summaries, and imported record counts are reconciled.
