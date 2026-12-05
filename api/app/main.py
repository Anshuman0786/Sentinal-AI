"""
SentinelAI FastAPI Backend Entrypoint.
Initializes database tables, seeds mock data, and registers routes.
"""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text

from app.config import settings
from app.database import Base, SessionLocal, engine
from app.routers import auth as auth_router
from app.routers import incidents as incidents_router
from app.seed import seed_database


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Create tables and seed demo data on startup."""
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        seed_database(db)
    finally:
        db.close()
    yield


app = FastAPI(
    title="SentinelAI API",
    description="AIOps Incident Grouping, Root Cause Ranking & Evidence-Backed Reporting API",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth_router.router)
app.include_router(incidents_router.router)


@app.get("/health", tags=["health"])
def health_check():
    """Verify API and database connectivity."""
    db_status = "ok"
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:
        db_status = f"error: {exc}"

    return {
        "status": "ok" if db_status == "ok" else "degraded",
        "service": "sentinel-api",
        "database": db_status,
    }
