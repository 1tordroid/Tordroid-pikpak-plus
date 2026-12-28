"""Authentication API Routes"""

import logging
import os
from datetime import UTC, datetime

from flask import Blueprint, jsonify, request

from app.api.utils.dependencies import get_supabase_service
from app.core import session
from app.core.auth import _request_token, create_access_token, get_current_user, require_auth
from app.core.config import AppConfig
from app.core.rate_limit import rate_limit
from app.core.turnstile import APP_CHECK_PAGE, SITE_KEY, require_turnstile
from app.services.user_service import InviteCodeError, UserService
from app.utils.validators import get_json_body, validate_email, validate_password

logger = logging.getLogger(__name__)

# Create blueprint
bp = Blueprint("auth", __name__)


def _session_hours(data) -> int:
    """24 h for the website; APP_SESSION_DAYS when the app asks to be remembered."""
    if isinstance(data, dict) and data.get("remember") is True:
        return AppConfig.APP_SESSION_DAYS * 24
    return AppConfig.JWT_EXPIRATION_HOURS


def _set_auth_cookie(response, token: str):
    """Set secure HttpOnly authentication cookie on response"""
    is_secure = request.is_secure or (
        request.headers.get("X-Forwarded-Proto", "").lower() == "https"
    )
    cookie_secure = os.getenv("COOKIE_SECURE", "").lower() in ("true", "1") or is_secure
    response.set_cookie(
        "access_token",
        token,
        httponly=True,
        secure=cookie_secure,
        samesite="Lax",
        path="/",
        max_age=AppConfig.JWT_EXPIRATION_HOURS * 3600,
    )
    return response


@bp.route("/app-check", methods=["GET"])
def app_check_page():
    """Turnstile page for the Android app's WebView (served here so it keeps
    working when the website pages are gone)"""
    return APP_CHECK_PAGE % SITE_KEY, 200, {
        "Content-Type": "text/html; charset=utf-8",
        "Cache-Control": "no-store",
        "X-Frame-Options": "DENY",
    }


@bp.route("/register", methods=["POST"])
@rate_limit("register", limit=5, window_seconds=3600)
@require_turnstile
def register():
    """User registration endpoint

    Request body:
        {
            "email": "user@example.com",
            "password": "securePassword123",
            "invite_code": "FAM-XXXX-XXXX"
        }
    """
    try:
        data, err = get_json_body(request)
        if err or data is None:
            if err:
                return err[0], err[1]
            return jsonify(
                {"error": "Bad Request", "message": "Missing request body"}
            ), 400

        invite_code = str(data.get("invite_code") or "").strip().upper()

        email_raw = data.get("email")
        password = data.get("password")

        if not email_raw or not password:
            return jsonify(
                {
                    "error": "Missing required fields",
                    "message": "Email and password are required",
                }
            ), 400

        # Email validation
        is_valid_email, email, _ = validate_email(email_raw)
        if not is_valid_email:
            return jsonify(
                {
                    "error": "Invalid email",
                    "message": "Please provide a valid email address",
                }
            ), 400

        # Password validation
        is_valid_pass, pass_err = validate_password(password, min_len=AppConfig.MIN_PASSWORD_LENGTH, max_len=128)
        if not is_valid_pass:
            if len(str(password)) < AppConfig.MIN_PASSWORD_LENGTH:
                return jsonify(
                    {
                        "error": "Weak password",
                        "message": f"Password must be at least {AppConfig.MIN_PASSWORD_LENGTH} characters long",
                    }
                ), 400
            return jsonify(
                {"error": "Invalid password", "message": pass_err or "Invalid password"}
            ), 400

        # Create user
        supabase_service = get_supabase_service()
        user_service = UserService(supabase_service)

        try:
            user = user_service.register_user(email, password, invite_code)
        except InviteCodeError as e:
            return jsonify({"error": "Invalid invite code", "message": str(e)}), 403
        except ValueError as e:
            return jsonify({"error": "Registration failed", "message": str(e)}), 400

        token = create_access_token(
            user,
            AppConfig.JWT_SECRET_KEY,
            _session_hours(data),
            not_after=user_service.access_ends_at(user),
        )

        response = jsonify(
            {
                "message": "Registration successful",
                "user": {
                    "email": user["email"],
                    "is_admin": user["is_admin"],
                    "access_expires_at": user.get("access_expires_at"),
                },
                "token": token,
            }
        )
        _set_auth_cookie(response, token)
        return response, 201

    except Exception as e:  # noqa: BLE001
        logger.error(f"Registration error: {e}")
        return jsonify(
            {"error": "Internal server error", "message": "Failed to register user"}
        ), 500


@bp.route("/login", methods=["POST"])
@rate_limit("login", limit=10, window_seconds=600)
@require_turnstile
def login():
    """User login endpoint

    Request body:
        {
            "email": "user@example.com",
            "password": "securePassword123"
        }
    """
    try:
        data, err = get_json_body(request)
        if err or data is None:
            if err:
                return err[0], err[1]
            return jsonify(
                {"error": "Bad Request", "message": "Missing request body"}
            ), 400

        email_raw = data.get("email")
        password = data.get("password")

        if not email_raw or not password:
            return jsonify(
                {
                    "error": "Missing credentials",
                    "message": "Email and password are required",
                }
            ), 400

        is_valid_email, email, _ = validate_email(email_raw)
        if not is_valid_email:
            email = str(email_raw).strip().lower()

        # Authenticate user
        supabase_service = get_supabase_service()
        user_service = UserService(supabase_service)

        user = user_service.authenticate_user(email, password)

        if not user:
            return jsonify(
                {
                    "error": "Authentication failed",
                    "message": "Invalid email or password",
                }
            ), 401

        # Check if user is blocked
        if user.get("blocked", False):
            return jsonify(
                {
                    "error": "Account blocked",
                    "message": "Your account has been blocked. Please contact support.",
                }
            ), 403

        if user_service.access_expired(user):
            return jsonify(
                {
                    "error": "Access expired",
                    "code": "access_expired",
                    "message": "Your family access has ended. Enter a new invite code to continue.",
                }
            ), 403

        token = create_access_token(
            user,
            AppConfig.JWT_SECRET_KEY,
            _session_hours(data),
            not_after=user_service.access_ends_at(user),
        )

        response = jsonify(
            {
                "message": "Login successful",
                "user": {
                    "email": user["email"],
                    "is_admin": user["is_admin"],
                    "blocked": user["blocked"],
                    "access_expires_at": user.get("access_expires_at"),
                },
                "token": token,
            }
        )
        _set_auth_cookie(response, token)
        return response, 200

    except Exception as e:  # noqa: BLE001
        logger.error(f"Login error: {e}")
        return jsonify(
            {"error": "Internal server error", "message": "Failed to process login"}
        ), 500


@bp.route("/redeem-invite", methods=["POST"])
@rate_limit("redeem", limit=5, window_seconds=3600)
@require_turnstile
def redeem_invite():
    """Add an invite code's days to an existing account.

    Works without a session (an expired account cannot sign in), so it
    checks the email and password itself.

    Request body:
        {"email": "...", "password": "...", "invite_code": "FAM-XXXX-XXXX"}
    """
    try:
        data, err = get_json_body(request)
        if err or data is None:
            if err:
                return err[0], err[1]
            return jsonify({"error": "Bad Request", "message": "Missing request body"}), 400

        email_raw = data.get("email")
        password = data.get("password")
        invite_code = str(data.get("invite_code") or "").strip().upper()
        if not email_raw or not password or not invite_code:
            return jsonify(
                {
                    "error": "Missing required fields",
                    "message": "Email, password and invite code are required",
                }
            ), 400

        is_valid_email, email, _ = validate_email(email_raw)
        if not is_valid_email:
            email = str(email_raw).strip().lower()

        user_service = UserService(get_supabase_service())
        user = user_service.authenticate_user(email, password)
        if not user:
            return jsonify(
                {"error": "Authentication failed", "message": "Invalid email or password"}
            ), 401
        if user.get("blocked", False):
            return jsonify(
                {
                    "error": "Account blocked",
                    "message": "Your account has been blocked. Please contact support.",
                }
            ), 403

        try:
            new_end = user_service.redeem_for_user(user["email"], invite_code)
        except InviteCodeError as e:
            return jsonify({"error": "Invalid invite code", "message": str(e)}), 403
        except ValueError as e:
            return jsonify({"error": "Not needed", "message": str(e)}), 400

        user["access_expires_at"] = new_end
        token = create_access_token(
            user,
            AppConfig.JWT_SECRET_KEY,
            _session_hours(data),
            not_after=user_service.access_ends_at(user),
        )
        response = jsonify(
            {
                "message": "Access extended",
                "user": {
                    "email": user["email"],
                    "is_admin": user["is_admin"],
                    "blocked": user["blocked"],
                    "access_expires_at": new_end,
                },
                "token": token,
            }
        )
        _set_auth_cookie(response, token)
        return response, 200

    except Exception as e:  # noqa: BLE001
        logger.error(f"Redeem invite error: {e}")
        return jsonify(
            {"error": "Internal server error", "message": "Failed to apply the invite code"}
        ), 500


@bp.route("/logout", methods=["POST"])
@require_auth
def logout():
    """Ends this session on the server and clears the browser cookies"""
    session.revoke(_request_token(), get_current_user())
    response = jsonify({"message": "Logout successful", "note": "Session terminated"})
    response.delete_cookie("access_token", path="/")
    response.delete_cookie("token", path="/")
    response.headers["Clear-Site-Data"] = '"cookies"'
    return response, 200


@bp.route("/session/device", methods=["POST"])
@rate_limit("device", limit=20, window_seconds=3600)
@require_auth
def bind_device():
    """Tie this session to the phone's own key: {"public_key": base64 DER, P-256}.

    The new token ends when the old one would have. The old one lives a few more minutes,
    in case the answer never reaches the phone.
    """
    data, err = get_json_body(request)
    if err or data is None:
        return err or (jsonify({"error": "Bad Request", "message": "Missing request body"}), 400)
    public_key = data.get("public_key")
    if not isinstance(public_key, str) or len(public_key) > 200 or session.load_device_key(public_key) is None:
        return jsonify({"error": "Bad Request", "message": "public_key is not valid"}), 400
    user = get_current_user()
    token = create_access_token(
        user,
        AppConfig.JWT_SECRET_KEY,
        AppConfig.APP_SESSION_DAYS * 24,
        not_after=datetime.fromtimestamp(user["exp"], UTC),
        device_key=public_key,
    )
    session.revoke(_request_token(), user, grace=300)
    return jsonify({"token": token}), 200


@bp.route("/me", methods=["GET"])
@require_auth
def get_me():
    """Get current user information from JWT token"""
    try:
        user_data = get_current_user()

        if not user_data:
            return jsonify(
                {
                    "error": "Authentication required",
                    "message": "Invalid or expired token",
                }
            ), 401

        # Fetch fresh user data from database
        supabase_service = get_supabase_service()
        user_service = UserService(supabase_service)

        user = user_service.get_user_by_email(user_data["email"])

        if not user:
            return jsonify(
                {"error": "User not found", "message": "User account no longer exists"}
            ), 404

        return jsonify(
            {
                "user": {
                    "email": user["email"],
                    "is_admin": user["is_admin"],
                    "blocked": user["blocked"],
                    "created_at": user["created_at"],
                    "access_expires_at": user.get("access_expires_at"),
                }
            }
        ), 200

    except Exception as e:  # noqa: BLE001
        logger.error(f"Get current user error: {e}")
        return jsonify(
            {
                "error": "Internal server error",
                "message": "Failed to fetch user information",
            }
        ), 500


@bp.route("/forgot-password", methods=["POST"])
@rate_limit("forgot", limit=5, window_seconds=3600)
def forgot_password():
    """Request password reset token

    Request body:
        {
            "email": "user@example.com"
        }
    """
    try:
        data, err = get_json_body(request)
        if err or data is None:
            return jsonify(
                {"error": "Missing email", "message": "Email is required"}
            ), 400

        email_raw = data.get("email")
        if not email_raw:
            return jsonify(
                {"error": "Missing email", "message": "Email is required"}
            ), 400

        is_valid_email, email, _ = validate_email(email_raw)
        if not is_valid_email:
            return jsonify(
                {
                    "error": "Invalid email",
                    "message": "Please provide a valid email address",
                }
            ), 400

        supabase_service = get_supabase_service()
        user_service = UserService(supabase_service)

        # Request password reset (always returns success to prevent user enumeration)
        user_service.request_password_reset(email)

        return jsonify(
            {
                "message": "If the email exists, a password reset link has been sent",
                "note": "Check your email for reset instructions",
            }
        ), 200

    except Exception as e:  # noqa: BLE001
        logger.error(f"Forgot password error: {e}")
        return jsonify(
            {
                "error": "Internal server error",
                "message": "Failed to process password reset request",
            }
        ), 500


@bp.route("/reset-password", methods=["POST"])
@rate_limit("reset", limit=10, window_seconds=3600)
def reset_password():
    """Reset password with token

    Request body:
        {
            "token": "reset_token_here",
            "new_password": "newSecurePassword123"
        }
    """
    try:
        data, err = get_json_body(request)
        if err or data is None:
            if err:
                return err[0], err[1]
            return jsonify(
                {"error": "Bad Request", "message": "Missing request body"}
            ), 400

        token = data.get("token")
        new_password = data.get("new_password")

        if not token or not new_password:
            return jsonify(
                {
                    "error": "Missing required fields",
                    "message": "Token and new password are required",
                }
            ), 400

        # Password validation
        is_valid_pass, pass_err = validate_password(
            new_password, min_len=AppConfig.MIN_PASSWORD_LENGTH, max_len=128
        )
        if not is_valid_pass:
            if len(str(new_password)) < AppConfig.MIN_PASSWORD_LENGTH:
                return jsonify(
                    {
                        "error": "Weak password",
                        "message": f"Password must be at least {AppConfig.MIN_PASSWORD_LENGTH} characters long",
                    }
                ), 400
            return jsonify(
                {"error": "Invalid password", "message": pass_err or "Invalid password"}
            ), 400

        supabase_service = get_supabase_service()
        user_service = UserService(supabase_service)

        # Reset password
        success = user_service.reset_password(token, new_password)

        if not success:
            return jsonify(
                {
                    "error": "Invalid or expired token",
                    "message": "Password reset token is invalid or has expired",
                }
            ), 400

        return jsonify(
            {
                "message": "Password reset successful",
                "note": "You can now login with your new password",
            }
        ), 200

    except Exception as e:  # noqa: BLE001
        logger.error(f"Reset password error: {e}")
        return jsonify(
            {"error": "Internal server error", "message": "Failed to reset password"}
        ), 500
