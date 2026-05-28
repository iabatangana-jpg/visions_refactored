"""
Unit tests for the security module.
Run with: pytest backend/tests/unit/test_security.py -v
"""

import os
import sys
import time
import pytest

# Set required env var before importing security module
os.environ["SECRET_KEY"] = "test-secret-key-minimum-32-characters-long!!"

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..'))

from app.security.auth import (
    hash_password, verify_password, validate_password_strength,
    create_access_token, decode_token, create_password_reset_token,
    verify_password_reset_token, check_account_lockout,
    record_failed_login, record_successful_login,
    sanitise_phone, sanitise_rssb, sanitise_nid,
    sanitise_name, sanitise_amount, sanitise_enum,
    mask_tin, mask_rssb, mask_nid,
    _login_attempts, _locked_until,
    MAX_LOGIN_ATTEMPTS,
)


# ── Password hashing ──────────────────────────────────────────────────────────

class TestPasswordHashing:

    def test_hash_is_not_plaintext(self):
        hashed = hash_password("MyPassword1!")
        assert hashed != "MyPassword1!"

    def test_verify_correct_password(self):
        hashed = hash_password("MyPassword1!")
        assert verify_password("MyPassword1!", hashed) is True

    def test_verify_wrong_password(self):
        hashed = hash_password("MyPassword1!")
        assert verify_password("WrongPassword1!", hashed) is False

    def test_same_password_different_hashes(self):
        """bcrypt uses random salt — same password produces different hashes."""
        h1 = hash_password("MyPassword1!")
        h2 = hash_password("MyPassword1!")
        assert h1 != h2

    def test_both_hashes_verify_correctly(self):
        h1 = hash_password("MyPassword1!")
        h2 = hash_password("MyPassword1!")
        assert verify_password("MyPassword1!", h1)
        assert verify_password("MyPassword1!", h2)


class TestPasswordValidation:

    def test_strong_password_no_errors(self):
        assert validate_password_strength("StrongPass1!") == []

    def test_too_short(self):
        errors = validate_password_strength("Ab1!")
        assert any("8 characters" in e for e in errors)

    def test_no_uppercase(self):
        errors = validate_password_strength("lowercase1!")
        assert any("uppercase" in e for e in errors)

    def test_no_number(self):
        errors = validate_password_strength("NoNumbers!")
        assert any("number" in e for e in errors)

    def test_no_special(self):
        errors = validate_password_strength("NoSpecial1")
        assert any("special" in e for e in errors)

    def test_multiple_failures(self):
        errors = validate_password_strength("weak")
        assert len(errors) >= 2


# ── JWT tokens ────────────────────────────────────────────────────────────────

class TestJWTTokens:

    def test_create_and_decode_access_token(self):
        token = create_access_token(employer_id=1, email="test@example.com")
        payload = decode_token(token)
        assert payload["sub"] == "1"
        assert payload["email"] == "test@example.com"
        assert payload["role"] == "employer"

    def test_operator_role_in_token(self):
        token = create_access_token(1, "admin@visionstalents.com", role="operator")
        payload = decode_token(token)
        assert payload["role"] == "operator"

    def test_invalid_token_raises_401(self):
        from fastapi import HTTPException
        with pytest.raises(HTTPException) as exc:
            decode_token("this.is.not.a.valid.token")
        assert exc.value.status_code == 401

    def test_tampered_token_raises_401(self):
        from fastapi import HTTPException
        token = create_access_token(1, "test@example.com")
        # Tamper with the token
        parts = token.split(".")
        parts[1] = parts[1] + "tampered"
        tampered = ".".join(parts)
        with pytest.raises(HTTPException) as exc:
            decode_token(tampered)
        assert exc.value.status_code == 401

    def test_password_reset_token_returns_email(self):
        token = create_password_reset_token("grace@example.com")
        email = verify_password_reset_token(token)
        assert email == "grace@example.com"

    def test_password_reset_wrong_type_raises(self):
        from fastapi import HTTPException
        # Access token should not work as reset token
        access_token = create_access_token(1, "grace@example.com")
        with pytest.raises(HTTPException):
            verify_password_reset_token(access_token)


# ── Account lockout ───────────────────────────────────────────────────────────

class TestAccountLockout:

    def setup_method(self):
        """Clear lockout state before each test."""
        _login_attempts.clear()
        _locked_until.clear()

    def test_no_lockout_initially(self):
        """Should not raise for a fresh identifier."""
        check_account_lockout("test@example.com")  # No exception

    def test_lockout_after_max_attempts(self):
        from fastapi import HTTPException
        email = "lockout_test@example.com"
        for _ in range(MAX_LOGIN_ATTEMPTS):
            record_failed_login(email)
        with pytest.raises(HTTPException) as exc:
            check_account_lockout(email)
        assert exc.value.status_code == 429

    def test_successful_login_clears_attempts(self):
        email = "clear_test@example.com"
        for _ in range(MAX_LOGIN_ATTEMPTS - 1):
            record_failed_login(email)
        record_successful_login(email)
        # Should not raise now
        check_account_lockout(email)

    def test_different_identifiers_independent(self):
        """Lockout of one email does not affect another."""
        email1 = "lock1@example.com"
        email2 = "lock2@example.com"
        for _ in range(MAX_LOGIN_ATTEMPTS):
            record_failed_login(email1)
        # email2 should still work
        check_account_lockout(email2)


# ── Input sanitisation ────────────────────────────────────────────────────────

class TestInputSanitisation:

    def test_valid_rwanda_phone(self):
        assert sanitise_phone("+250781234567") == "+250781234567"

    def test_phone_too_short_raises(self):
        with pytest.raises(ValueError):
            sanitise_phone("123")

    def test_phone_with_letters_raises(self):
        with pytest.raises(ValueError):
            sanitise_phone("abc12345678")

    def test_valid_rssb(self):
        assert sanitise_rssb("1234567A") == "1234567A"

    def test_rssb_lowercase_normalised(self):
        assert sanitise_rssb("1234567a") == "1234567A"

    def test_rssb_invalid_raises(self):
        with pytest.raises(ValueError):
            sanitise_rssb("12")

    def test_valid_nid(self):
        assert sanitise_nid("119800000123X") == "119800000123X"

    def test_valid_name(self):
        assert sanitise_name("Grace Mutoni") == "Grace Mutoni"

    def test_name_with_script_raises(self):
        with pytest.raises(ValueError):
            sanitise_name("<script>alert(1)</script>")

    def test_valid_amount(self):
        assert sanitise_amount(300_000) == 300_000
        assert sanitise_amount("300000") == 300_000
        assert sanitise_amount(300_000.5) == 300_000

    def test_negative_amount_raises(self):
        with pytest.raises(ValueError, match="negative"):
            sanitise_amount(-1)

    def test_unreasonably_large_amount_raises(self):
        with pytest.raises(ValueError, match="large"):
            sanitise_amount(200_000_000)

    def test_valid_enum(self):
        assert sanitise_enum("paye_rssb", ["paye_only", "paye_rssb"]) == "paye_rssb"

    def test_invalid_enum_raises(self):
        with pytest.raises(ValueError):
            sanitise_enum("invalid_value", ["paye_only", "paye_rssb"])


# ── Sensitive data masking ────────────────────────────────────────────────────

class TestDataMasking:

    def test_tin_masking(self):
        masked = mask_tin("123456789")
        assert masked.startswith("123")
        assert "•" in masked
        assert "456789" not in masked

    def test_rssb_masking(self):
        masked = mask_rssb("1234567A")
        assert masked.startswith("12")
        assert "34567A" not in masked

    def test_nid_masking_shows_first_and_last(self):
        masked = mask_nid("119800000123")
        assert masked.startswith("119")
        assert masked.endswith("123")
        assert "•" in masked

    def test_empty_string_masking(self):
        assert mask_tin("") == ""
        assert mask_rssb("") == ""
        assert mask_nid("") == ""
