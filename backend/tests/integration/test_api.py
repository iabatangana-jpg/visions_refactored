"""
Integration tests for the Visions Talents API.

These tests verify that API endpoints:
  - Accept valid inputs correctly
  - Reject invalid inputs with proper error codes
  - Enforce authentication
  - Enforce CSRF protection on writes
  - Return sanitised/masked data

Run with: pytest backend/tests/integration/test_api.py -v
Requires: pip install pytest httpx fastapi

Note: These tests use TestClient (in-process, no real DB).
      The DB layer is mocked at the ORM level.
"""

import os
import sys
import pytest

os.environ["SECRET_KEY"] = "test-secret-key-minimum-32-characters-long!!"
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..'))

try:
    from fastapi.testclient import TestClient
    from app.api.main import app
    from app.security.auth import create_access_token, generate_csrf_token

    client = TestClient(app, raise_server_exceptions=False)
    HAS_FASTAPI_TEST = True
except ImportError:
    HAS_FASTAPI_TEST = False


# ── Helpers ───────────────────────────────────────────────────────────────────

def auth_headers(employer_id=1, email="test@example.com", role="employer"):
    token = create_access_token(employer_id, email, role)
    return {"Authorization": f"Bearer {token}"}

def csrf_headers():
    token = generate_csrf_token()
    return {"X-CSRF-Token": token}, {f"csrf_token": token}

def authed_write_headers(employer_id=1, email="test@example.com"):
    """Headers for authenticated write requests with CSRF."""
    a_headers = auth_headers(employer_id, email)
    csrf_token = generate_csrf_token()
    a_headers["X-CSRF-Token"] = csrf_token
    return a_headers, {"csrf_token": csrf_token}


@pytest.mark.skipif(not HAS_FASTAPI_TEST, reason="httpx/fastapi not available")
class TestHealthCheck:

    def test_health_returns_ok(self):
        r = client.get("/health")
        assert r.status_code == 200
        assert r.json()["status"] == "ok"


@pytest.mark.skipif(not HAS_FASTAPI_TEST, reason="httpx/fastapi not available")
class TestAuthentication:

    def test_profile_requires_auth(self):
        """Unauthenticated request must be rejected."""
        r = client.get("/api/employer/profile")
        assert r.status_code == 401

    def test_employees_requires_auth(self):
        r = client.get("/api/employees")
        assert r.status_code == 401

    def test_invalid_token_rejected(self):
        r = client.get(
            "/api/employer/profile",
            headers={"Authorization": "Bearer invalid.token.here"}
        )
        assert r.status_code == 401

    def test_valid_token_accepted_on_profile(self):
        r = client.get("/api/employer/profile", headers=auth_headers())
        # Returns 200 (even though DB is mocked, auth passes)
        assert r.status_code == 200

    def test_operator_endpoint_rejects_employer(self):
        """Regular employer cannot access operator-only endpoints."""
        headers, cookies = authed_write_headers()
        r = client.get(
            "/api/admin/employers",
            headers=auth_headers(role="employer"),
            cookies=cookies,
        )
        assert r.status_code == 403

    def test_operator_endpoint_accepts_operator(self):
        headers = auth_headers(role="operator")
        r = client.get("/api/admin/employers", headers=headers)
        assert r.status_code == 200


@pytest.mark.skipif(not HAS_FASTAPI_TEST, reason="httpx/fastapi not available")
class TestCSRFProtection:

    def test_post_without_csrf_rejected(self):
        """POST without CSRF token must be rejected with 403."""
        r = client.post(
            "/api/notifications/respond",
            headers=auth_headers(),   # auth only, no CSRF
            json={"response": "no_changes", "period": "2026-03"},
        )
        assert r.status_code == 403

    def test_post_with_csrf_accepted(self):
        headers, cookies = authed_write_headers()
        r = client.post(
            "/api/notifications/respond",
            headers=headers,
            cookies=cookies,
            json={"response": "no_changes", "period": "2026-03"},
        )
        assert r.status_code == 200

    def test_mismatched_csrf_rejected(self):
        """Token in header must match cookie."""
        a_headers = auth_headers()
        a_headers["X-CSRF-Token"] = "wrong-token"
        r = client.post(
            "/api/notifications/respond",
            headers=a_headers,
            cookies={"csrf_token": "different-token"},
            json={"response": "no_changes", "period": "2026-03"},
        )
        assert r.status_code == 403


@pytest.mark.skipif(not HAS_FASTAPI_TEST, reason="httpx/fastapi not available")
class TestInputValidation:

    def test_employee_negative_salary_rejected(self):
        headers, cookies = authed_write_headers()
        r = client.post(
            "/api/employees",
            headers=headers,
            cookies=cookies,
            json={
                "family_name": "UWIMANA",
                "other_name":  "Alice",
                "nid":         "119800000123X",
                "salary_input": -1000,   # INVALID
                "input_type":  "net",
                "start_date":  "2024-01-01",
            },
        )
        assert r.status_code == 422

    def test_employee_zero_salary_rejected(self):
        headers, cookies = authed_write_headers()
        r = client.post(
            "/api/employees",
            headers=headers,
            cookies=cookies,
            json={
                "family_name": "UWIMANA",
                "other_name":  "Alice",
                "nid":         "119800000123X",
                "salary_input": 0,       # INVALID — must be > 0
                "input_type":  "net",
                "start_date":  "2024-01-01",
            },
        )
        assert r.status_code == 422

    def test_invalid_declaration_scope_rejected(self):
        headers, cookies = authed_write_headers()
        r = client.put(
            "/api/employer/profile",
            headers=headers,
            cookies=cookies,
            json={"declaration_scope": "invalid_value"},
        )
        assert r.status_code == 422

    def test_invalid_monthly_response_rejected(self):
        headers, cookies = authed_write_headers()
        r = client.post(
            "/api/notifications/respond",
            headers=headers,
            cookies=cookies,
            json={"response": "maybe_changes"},  # INVALID
        )
        assert r.status_code == 422

    def test_script_injection_in_name_rejected(self):
        headers, cookies = authed_write_headers()
        r = client.post(
            "/api/employees",
            headers=headers,
            cookies=cookies,
            json={
                "family_name": "<script>alert(1)</script>",  # INVALID
                "other_name":  "Alice",
                "nid":         "119800000123X",
                "salary_input": 300000,
                "input_type":  "net",
                "start_date":  "2024-01-01",
            },
        )
        assert r.status_code == 422

    def test_valid_employee_accepted(self):
        headers, cookies = authed_write_headers()
        r = client.post(
            "/api/employees",
            headers=headers,
            cookies=cookies,
            json={
                "family_name":   "UWIMANA",
                "other_name":    "Alice",
                "nid":           "119800000123X",
                "doc_type":      "national_id",
                "has_rssb":      True,
                "rssb_number":   "1234567A",
                "salary_input":  300000,
                "input_type":    "net",
                "transport_cash": 0,
                "other_benefits": 0,
                "start_date":    "2024-01-01",
            },
        )
        assert r.status_code == 201
        data = r.json()
        # NID must be masked in response
        assert "119800000123" not in data["employee"].get("nid", "")

    def test_payroll_invalid_input_type_rejected(self):
        headers, cookies = authed_write_headers()
        r = client.post(
            "/api/payroll/calculate",
            headers=headers,
            cookies=cookies,
            json={
                "period_year": 2026,
                "period_month": 3,
                "employees": [
                    {
                        "employee_id": 1,
                        "input_type": "banana",   # INVALID
                        "salary_input": 300000,
                    }
                ]
            },
        )
        assert r.status_code in (422, 400)


@pytest.mark.skipif(not HAS_FASTAPI_TEST, reason="httpx/fastapi not available")
class TestPayrollCalculation:

    def test_valid_payroll_returns_totals(self):
        headers, cookies = authed_write_headers()
        r = client.post(
            "/api/payroll/calculate",
            headers=headers,
            cookies=cookies,
            json={
                "period_year":  2026,
                "period_month": 3,
                "employees": [
                    {
                        "employee_id":  1,
                        "input_type":   "net",
                        "salary_input": 300000,
                        "transport_cash": 0,
                        "other_benefits": 0,
                        "terminal_benefits": 0,
                    }
                ]
            },
        )
        assert r.status_code == 200
        data = r.json()
        assert "totals" in data
        assert data["totals"]["employee_count"] == 1
        assert data["totals"]["total_to_declare"] > 0

    def test_payroll_net_round_trips(self):
        """The net paid in the result must match the input."""
        headers, cookies = authed_write_headers()
        r = client.post(
            "/api/payroll/calculate",
            headers=headers,
            cookies=cookies,
            json={
                "period_year": 2026, "period_month": 3,
                "employees": [{
                    "employee_id": 1, "input_type": "net",
                    "salary_input": 300000, "transport_cash": 0,
                    "other_benefits": 0, "terminal_benefits": 0,
                }]
            },
        )
        assert r.status_code == 200
        emp_result = r.json()["employees"][0]
        assert abs(emp_result["net_paid"] - 300000) <= 1


@pytest.mark.skipif(not HAS_FASTAPI_TEST, reason="httpx/fastapi not available")
class TestSecurityHeaders:

    def test_security_headers_present(self):
        r = client.get("/health")
        assert r.headers.get("X-Content-Type-Options") == "nosniff"
        assert r.headers.get("X-Frame-Options") == "DENY"
        assert "Strict-Transport-Security" in r.headers

    def test_no_stack_trace_on_error(self):
        """Internal errors must not expose stack traces."""
        r = client.get("/api/nonexistent-endpoint-xyz")
        assert r.status_code == 404
        response_text = r.text
        assert "Traceback" not in response_text
        assert "File " not in response_text


@pytest.mark.skipif(not HAS_FASTAPI_TEST, reason="httpx/fastapi not available")
class TestDataMaskingInResponses:

    def test_profile_tin_is_masked(self):
        r = client.get("/api/employer/profile", headers=auth_headers())
        assert r.status_code == 200
        profile = r.json()["employer"]
        if profile.get("tin_number"):
            assert "•" in profile["tin_number"]

    def test_profile_rssb_is_masked(self):
        r = client.get("/api/employer/profile", headers=auth_headers())
        profile = r.json()["employer"]
        if profile.get("rssb_number"):
            assert "•" in profile["rssb_number"]
