"""User Service Module - Handles user management operations"""

import logging
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

from app.core.auth import (
    create_password_reset_token,
    hash_password,
    verify_password,
    verify_reset_token,
)
from app.core.config import AppConfig
from app.core.session import forget_account
from app.services.email_service import EmailService

logger = logging.getLogger(__name__)

# No 0/O, 1/I/L, so codes read out over the phone are not mistyped
INVITE_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"


class InviteCodeError(ValueError):
    """The invite code is wrong, used up, revoked or past its date."""

    def __init__(self):
        super().__init__("That invite code is not valid. It may be used up or expired.")


class UserService:
    """Service for user management operations"""

    def __init__(self, supabase_service, email_service: EmailService | None = None):
        """Initialize UserService with SupabaseService dependency

        Args:
            supabase_service: Instance of SupabaseService for database operations
            email_service: Optional EmailService instance for email delivery
        """
        self.supabase_service = supabase_service
        self.email_service = email_service or EmailService()

    def register_user(self, email: str, password: str, invite_code: str) -> dict[str, Any]:
        """Create a family account with a time-limited invite code

        Raises:
            ValueError: If the email exists or the code is not valid
        """
        if self.supabase_service.get_user_by_email(email):
            raise ValueError("Email already registered")

        days = self.supabase_service.redeem_invite_code(invite_code)
        if not days:
            raise InviteCodeError()

        user = self.supabase_service.create_user(
            email,
            hash_password(password),
            is_admin=False,
            access_expires_at=(datetime.now(UTC) + timedelta(days=days)).isoformat(),
        )
        logger.info(f"New user registered: {email} ({days} days)")

        return {
            "email": user["email"],
            "is_admin": user.get("is_admin", False),
            "blocked": user.get("blocked", False),
            "created_at": user.get("created_at"),
            "access_expires_at": user.get("access_expires_at"),
        }

    def authenticate_user(self, email: str, password: str) -> dict[str, Any] | None:
        """Verify login credentials

        Args:
            email: User's email address
            password: Plain text password

        Returns:
            User information if credentials are valid, None otherwise
        """
        user = self.supabase_service.get_user_by_email(email)

        if not user:
            logger.warning(f"Login attempt for non-existent user: {email}")
            return None

        # Verify password
        if not verify_password(password, user["password_hash"]):
            logger.warning(f"Failed login attempt for user: {email}")
            return None

        logger.info(f"Successful login: {email}")

        # Return user without password hash
        return {
            "email": user["email"],
            "is_admin": user.get("is_admin", False),
            "blocked": user.get("blocked", False),
            "created_at": user.get("created_at"),
            "access_expires_at": user.get("access_expires_at"),
        }

    def get_user_by_email(self, email: str) -> dict[str, Any] | None:
        """Retrieve user information

        Args:
            email: User's email address

        Returns:
            User information without password hash, or None if not found
        """
        user = self.supabase_service.get_user_by_email(email)

        if not user:
            return None

        # Return user without password hash
        return {
            "email": user["email"],
            "is_admin": user.get("is_admin", False),
            "blocked": user.get("blocked", False),
            "created_at": user.get("created_at"),
            "access_expires_at": user.get("access_expires_at"),
        }

    def request_password_reset(self, email: str) -> bool:
        """Generate and store password reset token

        Args:
            email: User's email address

        Returns:
            True if reset token was generated, False if user not found
        """
        user = self.supabase_service.get_user_by_email(email)

        if not user:
            logger.warning(f"Password reset requested for non-existent user: {email}")
            # Return True anyway to prevent user enumeration
            return True

        # Generate reset token
        reset_token = create_password_reset_token()
        expires_at = datetime.now(UTC) + timedelta(
            hours=AppConfig.PASSWORD_RESET_TOKEN_EXPIRATION_HOURS
        )

        # Store token in database
        self.supabase_service.store_password_reset_token(email, reset_token, expires_at)

        logger.info(f"Password reset token generated for: {email}")

        # Send password reset email (falls back to dev logging if SMTP is unconfigured)
        self.email_service.send_password_reset_email(email, reset_token)

        return True

    def reset_password(self, token: str, new_password: str) -> bool:
        """Verify token and update password

        Args:
            token: Password reset token
            new_password: New plain text password

        Returns:
            True if password was reset successfully, False otherwise
        """
        # Get user by reset token
        user = self.supabase_service.get_user_by_reset_token(token)

        if not user:
            logger.warning("Invalid reset token provided")
            return False

        # Verify token is still valid
        if not verify_reset_token(
            token, user.get("reset_token"), user.get("reset_token_expires_at")
        ):
            return False

        # Hash new password
        password_hash = hash_password(new_password)

        # Update password
        self.supabase_service.update_user_password(user["email"], password_hash)
        forget_account(user["email"])

        # Clear reset token
        self.supabase_service.clear_password_reset_token(user["email"])

        logger.info(f"Password reset successful for: {user['email']}")

        return True

    def block_user(self, email: str) -> bool:
        """Block a user account

        Args:
            email: User's email address

        Returns:
            True if user was blocked successfully
        """
        self.supabase_service.update_user_blocked_status(email, True)
        forget_account(email)
        logger.info(f"User blocked: {email}")
        return True

    def unblock_user(self, email: str) -> bool:
        """Unblock a user account

        Args:
            email: User's email address

        Returns:
            True if user was unblocked successfully
        """
        self.supabase_service.update_user_blocked_status(email, False)
        forget_account(email)
        logger.info(f"User unblocked: {email}")
        return True

    # Family access

    @staticmethod
    def access_ends_at(user: dict[str, Any]) -> datetime | None:
        """When the user's access ends; None means no limit (admins always)."""
        if user.get("is_admin"):
            return None
        raw = user.get("access_expires_at")
        if not raw:
            return None
        ends = raw if isinstance(raw, datetime) else datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        return ends if ends.tzinfo else ends.replace(tzinfo=UTC)

    def access_expired(self, user: dict[str, Any]) -> bool:
        ends = self.access_ends_at(user)
        return ends is not None and ends <= datetime.now(UTC)

    def redeem_for_user(self, email: str, invite_code: str) -> str:
        """Add a code's days to an existing account, counted from now or from
        the current end date if that is later. Returns the new end date."""
        user = self.supabase_service.get_user_by_email(email)
        if not user:
            raise ValueError("User not found")
        current = self.access_ends_at(user)
        if current is None:
            # No limit already: do not use up a code that could not add anything
            raise ValueError("This account has no time limit, so it does not need a code")
        days = self.supabase_service.redeem_invite_code(invite_code)
        if not days:
            raise InviteCodeError()
        now = datetime.now(UTC)
        start = max(current, now)
        new_end = (start + timedelta(days=days)).isoformat()
        self.supabase_service.set_user_access_expiry(email, new_end)
        forget_account(email)
        logger.info(f"Access for {email} extended by {days} days")
        return new_end

    def set_user_access(self, email: str, action: str, days: int | None = None) -> str | None:
        """Admin: 'extend' by days, 'unlimited', or 'end' now. Returns the new end date."""
        user = self.supabase_service.get_user_by_email(email)
        if not user:
            raise ValueError("User not found")
        now = datetime.now(UTC)
        if action == "unlimited":
            new_end = None
        elif action == "end":
            new_end = now.isoformat()
        elif action == "extend":
            if not isinstance(days, int) or isinstance(days, bool) or not 1 <= days <= 3650:
                raise ValueError("days must be a whole number from 1 to 3650")
            current = self.access_ends_at(user)
            start = max(current, now) if current else now
            new_end = (start + timedelta(days=days)).isoformat()
        else:
            raise ValueError("action must be extend, unlimited or end")
        self.supabase_service.set_user_access_expiry(email, new_end)
        forget_account(email)
        logger.info(f"Access for {email} set to {new_end or 'no limit'}")
        return new_end

    def create_invite_code(
        self,
        access_days: int,
        max_uses: int = 1,
        valid_days: int | None = 7,
        label: str | None = None,
        created_by: str | None = None,
    ) -> dict[str, Any]:
        """Admin: make a new random invite code."""
        for name, value, high in (("access_days", access_days, 3650), ("max_uses", max_uses, 100)):
            if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= high:
                raise ValueError(f"{name} must be a whole number from 1 to {high}")
        if valid_days is not None and (
            not isinstance(valid_days, int) or isinstance(valid_days, bool) or not 1 <= valid_days <= 365
        ):
            raise ValueError("valid_days must be a whole number from 1 to 365")
        code = "FAM-" + "-".join(
            "".join(secrets.choice(INVITE_ALPHABET) for _ in range(4)) for _ in range(2)
        )
        return self.supabase_service.create_invite_code(
            {
                "code": code,
                "label": (label or "").strip()[:60] or None,
                "access_days": access_days,
                "max_uses": max_uses,
                "expires_at": (datetime.now(UTC) + timedelta(days=valid_days)).isoformat()
                if valid_days
                else None,
                "created_by": created_by,
            }
        )

    def is_user_blocked(self, email: str) -> bool:
        """Check if user is blocked

        Args:
            email: User's email address

        Returns:
            True if user is blocked, False otherwise
        """
        user = self.supabase_service.get_user_by_email(email)

        if not user:
            return False

        return user.get("blocked", False)

    def get_all_users(
        self, offset: int = 0, limit: int = 25, blocked_filter: bool | None = None
    ) -> dict[str, Any]:
        """Get paginated user list

        Args:
            offset: Pagination offset
            limit: Number of users to return
            blocked_filter: Filter by blocked status (None = all, True = blocked only, False = active only)

        Returns:
            Dictionary containing users and total count
        """
        return self.supabase_service.get_users_list(offset, limit, blocked_filter)

    def get_user_stats(self, email: str) -> dict[str, Any]:
        """Get user activity statistics

        Args:
            email: User's email address

        Returns:
            Dictionary containing user statistics
        """
        # Get user's task count
        user_tasks = self.supabase_service.get_user_tasks(email, 0, 1)
        task_count = user_tasks.get("count", 0)

        return {"email": email, "total_tasks": task_count}

    def create_user(
        self, email: str, password: str, is_admin: bool = False
    ) -> dict[str, Any]:
        """Create a new user account (admin operation)

        Args:
            email: User's email address
            password: Plain text password
            is_admin: Whether user has admin privileges

        Returns:
            Dictionary containing user information without password hash

        Raises:
            ValueError: If email already exists or validation fails
        """
        existing_user = self.supabase_service.get_user_by_email(email)
        if existing_user:
            raise ValueError("Email already registered")

        password_hash = hash_password(password)
        user = self.supabase_service.create_user(
            email, password_hash, is_admin=is_admin
        )

        logger.info(f"Admin created new user: {email}")

        return {
            "email": user["email"],
            "is_admin": user.get("is_admin", False),
            "blocked": user.get("blocked", False),
            "created_at": user.get("created_at"),
            "access_expires_at": user.get("access_expires_at"),
        }

    def delete_user(self, email: str) -> dict[str, Any]:
        """Delete a user account (admin operation)

        Args:
            email: User's email address

        Returns:
            Dictionary with deletion result

        Raises:
            ValueError: If user not found or operation is protected
        """
        user = self.supabase_service.get_user_by_email(email)
        if not user:
            raise ValueError("User not found")

        if user.get("is_admin", False):
            admin_count = self.supabase_service.get_admins_count()
            if admin_count <= 1:
                raise ValueError("Cannot delete the last admin user")

        self.supabase_service.delete_user(email)
        forget_account(email)
        logger.info(f"Admin deleted user: {email}")

        return {"message": "User deleted successfully", "email": email}

    def update_user_role(self, email: str, is_admin: bool) -> dict[str, Any]:
        """Update user's admin status (admin operation)

        Args:
            email: User's email address
            is_admin: New admin status

        Returns:
            Dictionary with update result

        Raises:
            ValueError: If user not found or operation is protected
        """
        user = self.supabase_service.get_user_by_email(email)
        if not user:
            raise ValueError("User not found")

        if not is_admin:
            admin_count = self.supabase_service.get_admins_count()
            if admin_count <= 1:
                raise ValueError("Cannot remove admin status from the last admin user")

        self.supabase_service.update_user_admin_status(email, is_admin)
        forget_account(email)
        logger.info(f"Admin updated role for {email}: is_admin={is_admin}")

        return {
            "message": "User role updated successfully",
            "email": email,
            "is_admin": is_admin,
        }

    def reset_user_password(self, email: str, new_password: str) -> dict[str, Any]:
        """Reset user password (admin override)

        Args:
            email: User's email address
            new_password: New plain text password

        Returns:
            Dictionary with reset result

        Raises:
            ValueError: If user not found or validation fails
        """
        user = self.supabase_service.get_user_by_email(email)
        if not user:
            raise ValueError("User not found")

        password_hash = hash_password(new_password)
        self.supabase_service.update_user_password(email, password_hash)
        forget_account(email)
        logger.info(f"Admin reset password for user: {email}")

        return {"message": "Password reset successfully", "email": email}

    def get_admins_count(self) -> int:
        """Get count of admin users

        Returns:
            Number of admin users
        """
        return self.supabase_service.get_admins_count()

    def bootstrap_admin_user(self) -> None:
        """Create admin user from environment variables on startup

        This is called during application initialization to ensure
        admin account exists based on ADMIN_EMAIL and ADMIN_PASSWORD env vars.
        """
        if not AppConfig.ADMIN_EMAIL or not AppConfig.ADMIN_PASSWORD:
            logger.warning(
                "ADMIN_EMAIL or ADMIN_PASSWORD not configured. Skipping admin bootstrap."
            )
            return

        # Check if admin already exists
        existing_admin = self.supabase_service.get_user_by_email(AppConfig.ADMIN_EMAIL)

        if existing_admin:
            if not existing_admin.get("is_admin"):
                logger.info(f"Updating existing user to admin: {AppConfig.ADMIN_EMAIL}")
                self.supabase_service.update_user_admin_status(
                    AppConfig.ADMIN_EMAIL, True
                )
            else:
                logger.info(f"Admin user already exists: {AppConfig.ADMIN_EMAIL}")
            return

        # Create admin user
        logger.info(f"Creating admin user: {AppConfig.ADMIN_EMAIL}")
        password_hash = hash_password(AppConfig.ADMIN_PASSWORD)

        self.supabase_service.create_user(
            AppConfig.ADMIN_EMAIL, password_hash, is_admin=True
        )

        logger.info(f"Admin user created successfully: {AppConfig.ADMIN_EMAIL}")
