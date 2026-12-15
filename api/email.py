"""Sign-in code emails. Delivery and ticket notifications are in ``notifications/email.py``."""

from __future__ import annotations

from notifications.email import EmailNotConfiguredError, send

__all__ = ["EmailNotConfiguredError", "send_otp_email"]

_OTP_EXPIRE_MINUTES: int = 10


def send_otp_email(email: str, otp: str) -> None:
    """Send a 6-digit OTP to the given address."""
    text = (
        f"Your NeuraDesk verification code is: {otp}\n\n"
        f"This code expires in {_OTP_EXPIRE_MINUTES} minutes.\n"
        "If you did not request this, you can safely ignore this email."
    )
    html = f"""
    <div style="font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;
                max-width:480px;margin:40px auto;padding:32px;
                background:#fff;border-radius:12px;border:1px solid #e2e8f0;">
      <h2 style="margin:0 0 4px;color:#4f46e5;font-size:20px;">NeuraDesk</h2>
      <p style="margin:0 0 24px;color:#64748b;font-size:14px;">Your email verification code</p>
      <div style="background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;
                  padding:28px;text-align:center;margin-bottom:24px;">
        <span style="font-size:40px;font-weight:800;letter-spacing:14px;
                     color:#1e293b;font-family:monospace;">{otp}</span>
      </div>
      <p style="margin:0;color:#94a3b8;font-size:13px;">
        Expires in {_OTP_EXPIRE_MINUTES} minutes. Did not request this? Ignore it.
      </p>
    </div>
    """
    send(email, "Your NeuraDesk verification code", text, html, required=True)
