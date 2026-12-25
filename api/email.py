"""Shared email utilities — OTP dispatch and ticket notifications."""

import os
import smtplib
import ssl
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from html import escape as _esc

import structlog

from core.config import get_settings

_cfg = get_settings()

log = structlog.get_logger(__name__)

_OTP_EXPIRE_MINUTES = 10

_SMTP_HOST = lambda: os.getenv("SMTP_HOST", "")  # noqa: E731
_SMTP_USER = lambda: os.getenv("SMTP_USER", "")  # noqa: E731
_SMTP_PASS = lambda: os.getenv("SMTP_PASS", "")  # noqa: E731
_SMTP_PORT = lambda: int(os.getenv("SMTP_PORT", "587"))  # noqa: E731
_FROM_ADDR = lambda: os.getenv("SMTP_FROM", _SMTP_USER()) or "noreply@neuradesk.ai"  # noqa: E731


class EmailNotConfiguredError(RuntimeError):
    """Raised when an email that must be delivered (e.g. a sign-in code) cannot be."""


def _is_production() -> bool:
    """True when running with APP_ENV=production (read per call, like the SMTP vars)."""
    return os.getenv("APP_ENV", "development") == "production"


def _smtp_ready() -> bool:
    """True when real emails can be sent."""
    return bool(_SMTP_HOST() and _SMTP_USER() and _SMTP_PASS())


def _send(to: str, subject: str, text_body: str, html_body: str, *, required: bool = False) -> None:
    """Send a MIME email via SMTP STARTTLS.

    Without SMTP configured: in development the message is logged (so the OTP can
    be read locally). In production the body is NEVER logged — it can hold sign-in
    and password-reset codes — and a ``required`` email (a code the user must
    receive) raises EmailNotConfiguredError instead of pretending it was sent.
    """
    host = _SMTP_HOST()
    user = _SMTP_USER()
    password = _SMTP_PASS()

    if not host or not user or not password:
        if _is_production():
            log.error("smtp.not_configured", subject=subject, required=required,
                      hint="Set SMTP_HOST/SMTP_USER/SMTP_PASS — emails are not being delivered")
            if required:
                raise EmailNotConfiguredError("Email delivery is not configured")
            return
        log.warning("smtp.not_configured", to=to, subject=subject,
                    hint="Set SMTP_HOST/SMTP_USER/SMTP_PASS in .env to send real emails",
                    body_preview=text_body[:200])
        return

    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = f"NeuraDesk <{_FROM_ADDR()}>"
    msg["To"] = to
    msg.attach(MIMEText(text_body, "plain"))
    msg.attach(MIMEText(html_body, "html"))

    ctx = ssl.create_default_context()
    try:
        with smtplib.SMTP(host, _SMTP_PORT(), timeout=_cfg.email_smtp_timeout) as server:
            server.ehlo()
            server.starttls(context=ctx)
            server.login(user, password)
            server.sendmail(_FROM_ADDR(), to, msg.as_string())
        log.info("email.sent", to=to, subject=subject)
    except Exception as exc:
        log.error("email.failed", to=to, subject=subject, error=str(exc))
        raise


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
    _send(email, "Your NeuraDesk verification code", text, html, required=True)


def send_escalation_alert(
    ticket_id: str,
    reason: str,
    assignee_group: str,
    priority: str,
    org_name: str,
    support_email: str,
) -> None:
    """Notify the support team that a ticket has been escalated and needs human attention."""
    if not support_email:
        log.warning("escalation.no_support_email", ticket_id=ticket_id)
        return
    short_id = ticket_id[:8]
    h_reason, h_org, h_group, h_pri = _esc(reason), _esc(org_name), _esc(assignee_group), _esc(priority)
    text = (
        f"NeuraDesk — Escalated Ticket [{short_id}]\n\n"
        f"Organisation: {org_name}\n"
        f"Assigned group: {assignee_group}\n"
        f"Priority: {priority}\n"
        f"Reason: {reason}\n\n"
        "Log in to the NeuraDesk admin dashboard to review and resolve this ticket."
    )
    html = f"""
    <div style="font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;
                max-width:520px;margin:40px auto;padding:32px;
                background:#fff;border-radius:12px;border:1px solid #e2e8f0;">
      <h2 style="margin:0 0 4px;color:#4f46e5;font-size:20px;">NeuraDesk</h2>
      <p style="margin:0 0 20px;color:#64748b;font-size:14px;">Escalated ticket — action required</p>
      <div style="background:#fffbeb;border:1px solid #fde68a;border-radius:8px;padding:16px 20px;margin-bottom:20px;">
        <p style="margin:0 0 8px;color:#92400e;font-size:14px;font-weight:600;">Ticket #{short_id} needs human review</p>
        <p style="margin:0;color:#92400e;font-size:13px;">{h_reason}</p>
      </div>
      <table style="width:100%;border-collapse:collapse;font-size:13px;color:#475569;">
        <tr><td style="padding:4px 0;font-weight:600;">Organisation</td><td>{h_org}</td></tr>
        <tr><td style="padding:4px 0;font-weight:600;">Assigned to</td><td>{h_group}</td></tr>
        <tr><td style="padding:4px 0;font-weight:600;">Priority</td><td>{h_pri}</td></tr>
      </table>
      <p style="margin-top:20px;color:#94a3b8;font-size:12px;">
        Log in to the NeuraDesk admin dashboard to view full details and resolve this ticket.
      </p>
    </div>
    """
    _send(support_email, f"[{priority}] Escalated ticket requires attention — {org_name}".replace("\n", " "), text, html)


def send_ticket_notification(
    email: str,
    ticket_id: str,
    status: str,
    resolution: str | None,
    escalation_reason: str | None,
    assignee_group: str | None = None,
) -> None:
    """Notify the ticket owner that their ticket has been resolved or escalated."""
    if status == "resolved":
        subject = "Your NeuraDesk request has been resolved"
        detail_text = f"Resolution:\n{resolution}" if resolution else "Your request was handled automatically."
        detail_html = (
            f'<div style="background:#f0fdf4;border:1px solid #bbf7d0;border-radius:8px;padding:16px 20px;margin:16px 0;">'
            f'<p style="margin:0;color:#166534;font-size:14px;">{_esc(resolution or "Your request was handled automatically.")}</p>'
            f'</div>'
        )
        accent = "#16a34a"
        badge = "Resolved"
    else:
        subject = "Your NeuraDesk request has been escalated"
        group_label = assignee_group or "support team"
        escalation_body = escalation_reason or "Your request needs human attention."
        detail_text = (
            f"Reason:\n{escalation_body}\n\n"
            f"Assigned to: {group_label}"
        )
        detail_html = (
            f'<div style="background:#fffbeb;border:1px solid #fde68a;border-radius:8px;padding:16px 20px;margin:16px 0;">'
            f'<p style="margin:0 0 8px;color:#92400e;font-size:14px;">{_esc(escalation_body)}</p>'
            f'<p style="margin:0;color:#b45309;font-size:13px;">'
            f'Assigned to: <strong>{_esc(group_label)}</strong>'
            f'</p>'
            f'</div>'
        )
        accent = "#d97706"
        badge = "Escalated to human queue"

    text = f"""NeuraDesk — Ticket Update

Ticket ID: {ticket_id}
Status: {status.capitalize()}

{detail_text}

Log in to NeuraDesk to view the full details.
"""
    html = f"""
    <div style="font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;
                max-width:520px;margin:40px auto;padding:32px;
                background:#fff;border-radius:12px;border:1px solid #e2e8f0;">
      <h2 style="margin:0 0 4px;color:#4f46e5;font-size:20px;">NeuraDesk</h2>
      <p style="margin:0 0 20px;color:#64748b;font-size:14px;">Ticket update</p>
      <div style="display:inline-block;background:{accent}1a;border:1px solid {accent}33;
                  border-radius:99px;padding:4px 12px;margin-bottom:16px;">
        <span style="color:{accent};font-size:13px;font-weight:600;">{badge}</span>
      </div>
      {detail_html}
      <p style="color:#94a3b8;font-size:12px;margin-top:20px;">
        Ticket ID: <code style="font-family:monospace;">{ticket_id[:8]}…</code>
      </p>
    </div>
    """
    _send(email, subject, text, html)


def send_notice(email: str, subject: str, heading: str, body: str) -> None:
    """A short plain message: an approval, an assignment, a reminder."""
    text = f"NeuraDesk — {heading}\n\n{body}\n"
    html = f"""
    <div style="font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;
                max-width:520px;margin:40px auto;padding:32px;
                background:#fff;border-radius:12px;border:1px solid #e2e8f0;">
      <h2 style="margin:0 0 4px;color:#4f46e5;font-size:20px;">NeuraDesk</h2>
      <p style="margin:0 0 16px;color:#4f46e5;font-size:14px;font-weight:600;">{_esc(heading)}</p>
      <div style="color:#334155;font-size:14px;white-space:pre-wrap;">{_esc(body)}</div>
    </div>
    """
    # A name can hold a line break, which would end the subject header.
    _send(email, " ".join(subject.split()), text, html)


def send_admin_reply(email: str, ticket_id: str, message: str | None, *, resolved: bool) -> None:
    """Tell the ticket owner that a person resolved their ticket or wrote to them."""
    if resolved:
        subject, badge, accent = "Your NeuraDesk request has been resolved", "Resolved", "#16a34a"
        body = message or "Your support team has marked this request as resolved."
    else:
        subject, badge, accent = "New message about your NeuraDesk request", "New message", "#4f46e5"
        body = message or ""
    text = (
        f"NeuraDesk — {badge}\n\n{body}\n\n"
        f"Ticket ID: {ticket_id}\nSee the full request under My Tickets in NeuraDesk.\n"
    )
    html = f"""
    <div style="font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;
                max-width:520px;margin:40px auto;padding:32px;
                background:#fff;border-radius:12px;border:1px solid #e2e8f0;">
      <h2 style="margin:0 0 4px;color:#4f46e5;font-size:20px;">NeuraDesk</h2>
      <p style="margin:0 0 16px;color:{accent};font-size:14px;font-weight:600;">{badge}</p>
      <div style="background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;padding:16px 20px;
                  color:#334155;font-size:14px;white-space:pre-wrap;">{_esc(body)}</div>
      <p style="color:#94a3b8;font-size:12px;margin-top:20px;">
        Ticket ID: <code style="font-family:monospace;">{ticket_id[:8]}…</code> · See it under My Tickets in NeuraDesk.
      </p>
    </div>
    """
    _send(email, subject, text, html)
