# AI FinTrack

AI FinTrack is a business-scoped financial management application with a React/Vite frontend and FastAPI API. The current implementation supports account registration and login, business workspaces, transaction CRUD, dashboard summaries, customer and supplier contact records, CSV exports, and an integration event log.

> This is a working starter release, not the complete accounting product described in the project brief. Customer/supplier payment ledgers, overdue aging, PDF exports, password reset, profile editing, configurable AI insights, audit-log browsing, and comprehensive reports are not implemented yet. Figures are a simplified management view, not accounting or tax advice.

## Requirements

- Node.js 20.19+ or 22.12+ and npm
- Python 3.11+
- MySQL 8+ for a shared/local MySQL database (SQLite is the default development fallback)

Python 3.14 is installed in the current environment through the Windows `py` launcher. The `python` command currently redirects to the Microsoft Store alias; use `py` to create the virtual environment, then use its activated `python` command.

## Run locally

1. Install frontend packages and start Vite:

   ```powershell
   cd frontend
   npm install
   Copy-Item .env.example .env.local
   npm run dev
   ```

2. In another terminal, prepare and start the backend. From the repository root:

   ```powershell
   cd backend
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   python -m pip install -r requirements.txt
   Copy-Item .env.example .env
   ```

   Configure `DATABASE_URL` and `JWT_SECRET_KEY` in `backend/.env`. For a quick local SQLite run, use `DATABASE_URL=sqlite:///./fintrack.db`. Then initialize the schema and run the API:

   ```powershell
   alembic upgrade head
   uvicorn app.main:app --reload
   ```

   The API documentation is served at `http://localhost:8000/docs`; Vite runs at `http://localhost:5173`.

3. Register a workspace in the application. No demo financial records are inserted automatically.

For MySQL, create an empty database named `ai_fintrack`, then set a URL like `mysql+pymysql://fintrack:YOUR_PASSWORD@localhost:3306/ai_fintrack`. Do not commit `.env` files or use the development JWT fallback in production. Set `APP_ENV=production`, a long random `JWT_SECRET_KEY`, a restricted `CORS_ORIGINS`, and a managed/secrets-backed database credential before deployment.

## Checks

```powershell
# Frontend
cd frontend
npm run build
npm run lint

# Backend, from backend/
python -m pytest
```

The frontend production build was verified, and the Vite development server is running at `http://127.0.0.1:5173/`. Backend tests are included and syntax compilation passed, but pytest is currently blocked because Windows Application Control rejects SQLAlchemy's compiled extension DLL in this environment. The frontend remains usable for login once the API is started.

## API overview

All business endpoints require `Authorization: Bearer <access_token>`. Each account belongs to a business, and data queries are constrained to that business. Key routes:

- `POST /api/v1/auth/register`, `POST /api/v1/auth/login`, `GET /api/v1/auth/me`
- `GET|POST /api/v1/transactions`, `PUT|DELETE /api/v1/transactions/{transaction_id}`
- `GET /api/v1/dashboard/summary?start=YYYY-MM-DD&end=YYYY-MM-DD`
- `GET|POST /api/v1/customers`, `GET|POST /api/v1/suppliers`
- `GET|POST /api/v1/invoices` for business-scoped overdue invoice records
- `GET /api/v1/integrations/sns/workflows`, `/status`, `/events`, and `/activity`; SNS trigger, retry, and callback routes are documented in the integration guide
- `GET /api/v1/insights` returns an explicit not-configured response; no AI claims are generated
- `POST /api/v1/integrations/events`, `GET /api/v1/integrations/events`, `GET /api/v1/integrations/events/{event_id}`
- `POST /api/v1/integrations/webhooks/test`, `GET /api/v1/integrations/health`

See the [SNS Workbench integration guide](docs/SNS_WORKBENCH_INTEGRATION.md) for connection setup, workflow mapping, configuration, and verification requirements.
