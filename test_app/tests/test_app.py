"""
test_app/tests/test_app.py — Failing test suite

These tests expose the bugs in app.py.
GitHub Actions runs these on every push; failures fire NEXUS webhooks.
"""

import pytest
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from app import app


@pytest.fixture
def client():
    app.config["TESTING"] = True
    with app.test_client() as c:
        yield c


class TestHealthEndpoint:
    def test_health_returns_ok(self, client):
        resp = client.get("/health")
        assert resp.status_code == 200
        assert resp.json["status"] == "ok"


class TestGetUser:
    def test_valid_integer_id(self, client):
        """Should return 404 for missing user, not crash."""
        resp = client.get("/users/1")
        assert resp.status_code in (200, 404)

    def test_string_id_raises_value_error(self, client):
        """BUG: /users/abc raises ValueError — should return 400."""
        resp = client.get("/users/abc")
        # Correct behaviour: 400 Bad Request
        # Current behaviour: 500 Internal Server Error (uncaught ValueError)
        assert resp.status_code == 400, (
            f"Expected 400 for non-integer user_id, got {resp.status_code}. "
            "The app crashes with ValueError instead of returning a proper error response."
        )

    def test_sql_injection_blocked(self, client):
        """BUG: SQL injection via f-string — raw query is never sanitised."""
        malicious = "1 OR 1=1"
        resp = client.get(f"/users/{malicious}")
        # Should be 400 (invalid ID), not 200 (all rows returned)
        assert resp.status_code == 400, (
            "SQL injection not blocked — endpoint accepted unvalidated input."
        )


class TestStats:
    def test_stats_empty_db(self, client):
        """BUG: ZeroDivisionError when users table is empty."""
        resp = client.get("/stats")
        assert resp.status_code == 200, (
            f"Expected 200 from /stats, got {resp.status_code}. "
            "Crashes with ZeroDivisionError on empty table."
        )

    def test_stats_has_required_fields(self, client):
        resp = client.get("/stats")
        if resp.status_code == 200:
            data = resp.json
            assert "total" in data
            assert "active" in data
            assert "ratio" in data


class TestAdminEndpoint:
    def test_admin_requires_auth(self, client):
        """BUG: /admin/users has no authentication — publicly accessible."""
        resp = client.get("/admin/users")
        assert resp.status_code == 401, (
            f"Expected 401 Unauthorized, got {resp.status_code}. "
            "Admin endpoint is publicly accessible without credentials."
        )


class TestPayment:
    def test_negative_amount_rejected(self, client):
        """BUG: Negative payment amounts are accepted without validation."""
        resp = client.post(
            "/payment",
            json={"amount": -999},
            content_type="application/json",
        )
        assert resp.status_code == 400, (
            f"Expected 400 for negative amount, got {resp.status_code}. "
            "Payment endpoint accepts negative values."
        )

    def test_missing_amount_rejected(self, client):
        resp = client.post(
            "/payment",
            json={},
            content_type="application/json",
        )
        assert resp.status_code == 400
