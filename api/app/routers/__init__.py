"""REST routers mounted under /api/v1."""

from app.routers import auth, incidents, orgs, platform, projects, telemetry

ROUTERS = [auth.router, orgs.router, projects.router, telemetry.router, incidents.router, platform.router, platform.public_router]
