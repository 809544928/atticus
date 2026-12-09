"""Tests for API routes."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from atticus.api.routes import health_check, router


class TestHealthCheck:
    """Tests for health check endpoint."""

    @pytest.mark.asyncio
    async def test_health_check_returns_healthy(self):
        """Test health check returns healthy status."""
        result = await health_check()
        assert result["status"] == "healthy"
        assert result["service"] == "atticus"


class TestRouter:
    """Tests for router configuration."""

    def test_router_exists(self):
        """Test router is defined."""
        assert router is not None

    def test_router_has_health_endpoints(self):
        """Test router has health check endpoints."""
        route_paths = [r.path for r in router.routes]
        assert "/health" in route_paths or "/healthCheck" in route_paths


class TestHealthCheckIntegration:
    """Integration tests for health check endpoints."""

    @pytest.fixture
    def app(self):
        """Create FastAPI app with router."""
        app = FastAPI()
        app.include_router(router)
        return app

    @pytest.fixture
    def client(self, app):
        """Create test client."""
        return TestClient(app)

    def test_health_endpoint(self, client):
        """Test /health endpoint via TestClient."""
        response = client.get("/health")

        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "healthy"
        assert data["service"] == "atticus"

    def test_health_check_endpoint(self, client):
        """Test /healthCheck endpoint via TestClient."""
        response = client.get("/healthCheck")

        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "healthy"
