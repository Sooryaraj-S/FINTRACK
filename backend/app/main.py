import os
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from pymongo.errors import PyMongoError

from .database import close_database, ensure_database, get_db
from .routers import (auth_router, customers_router, dashboard_router, integrations_router,
                      insights_router, invoices_router, suppliers_router, transactions_router)
from .integrations.sns_workbench.webhook import router as sns_webhook_router


@asynccontextmanager
async def lifespan(_: FastAPI):
    ensure_database()
    try:
        yield
    finally:
        close_database()


app = FastAPI(title="AI FinTrack API", version="1.0.0", lifespan=lifespan,
              description="Business-scoped financial management API. See /docs for OpenAPI.")
_origins = [origin.strip() for origin in os.getenv(
    "CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173"
).split(",") if origin.strip()]
app.add_middleware(CORSMiddleware, allow_origins=_origins, allow_credentials=True,
                   allow_methods=["GET", "POST", "PUT", "DELETE"], allow_headers=["Authorization", "Content-Type"])
for router in (auth_router, transactions_router, dashboard_router, customers_router, suppliers_router,
               invoices_router, integrations_router, insights_router, sns_webhook_router):
    app.include_router(router)


@app.get("/api/v1/health", tags=["health"])
def health(database=Depends(get_db)):
    try:
        database.command("ping")
    except PyMongoError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="MongoDB is unavailable",
        ) from exc
    return {"status": "ok", "database": "connected"}
