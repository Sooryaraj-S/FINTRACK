# AI FinTrack

AI FinTrack is a business-scoped financial management application with a React/Vite frontend and FastAPI API. It supports account registration and login, transaction CRUD, dashboard summaries, customer and supplier records, invoice reminders, CSV exports, financial insights calculated from recorded transactions, and optional webhook events.

The backend uses MongoDB with PyMongo. Financial transaction amounts are stored as integer paise (`amountPaise`); the existing UI/API also expose rupee amounts for compatibility. Figures are a simplified management view, not accounting or tax advice.

## Requirements

- Node.js 20.19+ or 22.12+ and npm
- Python 3.11+
- A MongoDB Atlas cluster (or local MongoDB for development)

## Configure MongoDB Atlas

1. Create an Atlas cluster and a database user with access only to the FinTrack database.
2. In Atlas Network Access, allow only the developer machine or deployed backend egress IPs. Avoid opening access to `0.0.0.0/0`.
3. Copy the Atlas Python driver connection string. Replace its username/password placeholders and URL-encode special characters in the password.
4. Configure the connection only in `backend/.env`; never place it in frontend environment variables or commit it.

Example backend configuration:

```dotenv
APP_ENV=development
MONGODB_URI=mongodb+srv://<username>:<password>@<cluster-host>/?retryWrites=true&w=majority
MONGODB_DATABASE=fintrack
JWT_SECRET_KEY=<long-random-secret>
ACCESS_TOKEN_MINUTES=60
CORS_ORIGINS=http://localhost:5173,http://127.0.0.1:5173
```

For local development, `MONGODB_URI=mongodb://localhost:27017` can be used. The application pings MongoDB at startup, creates/updates collection validators and indexes, and reports database connectivity from `GET /api/v1/health`. A successful test against the in-memory test database does not prove that an Atlas cluster is reachable.

## Run locally

From the repository root, start the frontend:

```powershell
cd frontend
npm install
Copy-Item .env.example .env.local
npm run dev
```

In another PowerShell terminal, configure and start the backend:

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
# Edit backend/.env with the MongoDB URI and a private JWT secret.
uvicorn app.main:app --reload
```

There are no Alembic commands for MongoDB. The API docs are available at `http://localhost:8000/docs`; Vite runs at `http://localhost:5173`.

## Existing MySQL data import

The MySQL/Alembic migration files are retained for reference and are not used by the running FastAPI application. Do not remove the old database or migration files until the Atlas import and application-level record checks are complete.

The optional one-time importer maps the existing relational tables and foreign keys into MongoDB ObjectIds, generates business keys, converts transaction currency values to integer paise, and imports customers, suppliers, invoices, categories, integration events, and audit records. It refuses to merge into a non-empty target and uses an Atlas transaction. Back up both databases first.

From `backend/`, provide the legacy MySQL source credentials and the Atlas settings in `backend/.env`, then run:

```powershell
python -m pip install -r requirements-migration.txt
$env:LEGACY_MYSQL_HOST = "your-mysql-host"
$env:LEGACY_MYSQL_PORT = "3306"
$env:LEGACY_MYSQL_USER = "migration-user"
$env:LEGACY_MYSQL_PASSWORD = "use-a-secret-store-or-private-shell"
$env:LEGACY_MYSQL_DATABASE = "ai_fintrack"
python -m scripts.migrate_mysql_to_mongodb
```

Verify the import by comparing the printed source counts with the Atlas collection counts and by signing in, viewing existing transactions, and checking dashboard totals before switching traffic. The importer has not been run against a production MySQL or Atlas database in this environment.

## Transaction API

All transaction endpoints require the existing JWT bearer token. A user may access only the business linked to their account. For SNS Agent Workbench, place an HTTP Request node after its validation node and call the backend (store the bearer token in the Workbench credential store, not in frontend code):

```http
POST http://localhost:8000/api/v1/transactions
Authorization: Bearer <FinTrack access token>
Content-Type: application/json
Idempotency-Key: <unique-workflow-event-id>
```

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

The accepted new contract initially allows `income`, `expense`, and `purchase`; paise must be a positive integer. The endpoint verifies that `businessId` matches the authenticated user's workspace. It returns the saved transaction with an ObjectId `id` and `amountPaise`. Repeating an identical request with the same `Idempotency-Key` returns the existing transaction; reusing that key for different transaction data returns `409`.

The list endpoint supports `businessId`, `type`, `category`, `startDate`, and `endDate` filters, e.g.:

```text
GET /api/v1/transactions?businessId=BUS...&type=income&category=Sales&startDate=2026-12-01&endDate=2026-12-31
```

The previous flat snake_case transaction request remains supported for the existing React UI and financial types (`sale`, `customer_payment`, `supplier_payment`). New integration clients should use the nested paise contract.

### PowerShell smoke checks

Start the backend with the intended Atlas environment, then check connectivity and authenticate:

```powershell
Invoke-RestMethod http://localhost:8000/api/v1/health
$credentials = @{
  email = "owner@example.com"
  password = "your-password"
} | ConvertTo-Json
$session = Invoke-RestMethod -Method Post `
  -Uri http://localhost:8000/api/v1/auth/login `
  -ContentType "application/json" -Body $credentials
$headers = @{ Authorization = "Bearer $($session.access_token)" }
$businessId = $session.user.business.businessId
```

Create and retrieve a paise-based transaction:

```powershell
$body = @{
  businessId = $businessId
  transaction = @{
    amountPaise = 150000
    description = "Daily product sales"
    paymentMethod = "cash"
    type = "income"
    transactionDate = (Get-Date -Format "yyyy-MM-dd")
    category = "Sales"
  }
} | ConvertTo-Json -Depth 4
Invoke-RestMethod -Method Post `
  -Uri http://localhost:8000/api/v1/transactions `
  -Headers $headers -ContentType "application/json" -Body $body
Invoke-RestMethod -Uri "http://localhost:8000/api/v1/transactions?businessId=$businessId" `
  -Headers $headers
```

These commands have not been run against Atlas here; `/health` confirms connectivity only when executed in the configured environment.

## SNS Agent Workbench

The Workbench HTTP Request node that creates a transaction should call the authenticated `POST /api/v1/transactions` endpoint above. FinTrack validates and persists the record before scheduling its optional outbound transaction webhook. Configure `SNS_WF_TRANSACTION_URL` only when Workbench is also intended to receive post-commit notifications; avoid wiring that notification back to the transaction-creation endpoint, which could create a loop or duplicate transaction.

SNS Workbench is not assumed to implement undocumented endpoints or callback behavior. The optional outbound webhook uses JSON POST, a configured authentication header, retry/backoff, idempotency key, and a business-scoped notification log. Platform-specific URL, auth, payload, and callback details must be verified with the actual Workbench workspace. See [the integration guide](docs/SNS_WORKBENCH_INTEGRATION.md).

## Checks

```powershell
# Frontend
cd frontend
npm run build
npm run lint

# Backend; run from backend/
cd ..\backend
python -m pytest
```

Backend tests use `mongomock`, so they verify application data behavior but do not validate live MongoDB credentials or Atlas network access.

## API overview

- `POST /api/v1/auth/register`, `POST /api/v1/auth/login`, `GET /api/v1/auth/me`
- `GET|POST /api/v1/transactions`, `PUT|DELETE /api/v1/transactions/{transaction_id}`
- `GET /api/v1/dashboard/summary?start=YYYY-MM-DD&end=YYYY-MM-DD`
- `GET|POST /api/v1/customers`, `GET|POST /api/v1/suppliers`
- `GET|POST /api/v1/invoices`
- `GET /api/v1/integrations/sns/workflows`, `/status`, `/events`, `/activity`; see the integration guide for triggers and callbacks
- `GET /api/v1/insights`
- `POST /api/v1/integrations/events`, `GET /api/v1/integrations/events`, `GET /api/v1/integrations/events/{event_id}`
- `GET /api/v1/health` (performs a MongoDB ping)

OpenAPI docs at `/docs` are generated from the current FastAPI request and response schemas.
