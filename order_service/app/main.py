from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import get_settings
from app.database import engine, Base
from app.models import order, order_status_log, order_counter, payment, legal_entity, seller, document, tariff, contract, fuel_type_catalog, client_object, transport  # noqa: F401 — register all models
from app.routers import orders, fuel_types, payments, legal_entity as legal_entity_router, documents, finance, tariffs, clients as clients_router, contracts as contracts_router, client_objects as client_objects_router, sellers as sellers_router
from app.routers import transport_directory as transport_directory_router
from app.routers import transport_orders as transport_orders_router
from app.routers import internal as internal_router

settings = get_settings()

# Известные небезопасные значения (плейсхолдеры + example-значения из .env репозитория).
_INSECURE_JWT_SECRETS = frozenset({
    "change-me-to-a-very-long-random-secret",
    "baltoil-super-secret-jwt-key-change-in-production-2026",
})
_INSECURE_INTERNAL_SECRETS = frozenset({
    "baltoil-internal-secret-2026",
})


def _assert_prod_secrets_safe() -> None:
    if settings.app_env != "production":
        return
    issues = []
    if settings.jwt_secret_key in _INSECURE_JWT_SECRETS or len(settings.jwt_secret_key) < 32:
        issues.append("JWT_SECRET_KEY")
    if settings.internal_api_secret in _INSECURE_INTERNAL_SECRETS:
        issues.append("INTERNAL_API_SECRET")
    if any("localhost" in o for o in settings.cors_origins) or "*" in settings.cors_origins:
        issues.append("ALLOWED_ORIGINS")
    if issues:
        raise RuntimeError("Небезопасные дефолты в production: " + ", ".join(issues))


@asynccontextmanager
async def lifespan(app: FastAPI):
    _assert_prod_secrets_safe()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    try:
        from app.database import AsyncSessionLocal
        from app.services import fuel_type_service
        async with AsyncSessionLocal() as _db:
            await fuel_type_service.refresh_labels(_db)
    except Exception:  # документы не должны ронять старт: останутся прежние названия
        import logging
        logging.getLogger(__name__).warning("fuel labels cache not loaded", exc_info=True)
    yield
    await engine.dispose()


app = FastAPI(
    title="BaltOIL Order Service",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(orders.router, prefix="/api/v1")
app.include_router(fuel_types.router, prefix="/api/v1")
app.include_router(payments.router, prefix="/api/v1")
app.include_router(legal_entity_router.router, prefix="/api/v1")
app.include_router(sellers_router.router, prefix="/api/v1")
app.include_router(documents.router, prefix="/api/v1")
app.include_router(finance.router, prefix="/api/v1")
app.include_router(tariffs.router, prefix="/api/v1")
app.include_router(clients_router.router, prefix="/api/v1")
app.include_router(contracts_router.router, prefix="/api/v1")
app.include_router(client_objects_router.router, prefix="/api/v1")
app.include_router(transport_directory_router.router, prefix="/api/v1")
app.include_router(transport_orders_router.router, prefix="/api/v1")
app.include_router(internal_router.router, prefix="/api/v1")


@app.get("/health")
async def health():
    return {"status": "ok", "service": "order"}
