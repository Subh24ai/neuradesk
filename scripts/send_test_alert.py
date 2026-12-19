"""Send a test alert, to check ALERT_EMAIL and ALERT_SLACK_WEBHOOK_URL.

    python -m scripts.send_test_alert
"""

import sys

from dotenv import load_dotenv

from core.alerts import alerts_configured, deliver


def main() -> int:
    """Returns 0 when every configured channel accepted the message."""
    load_dotenv()
    if not alerts_configured():
        print("No alerts are set up. Add ALERT_EMAIL or ALERT_SLACK_WEBHOOK_URL to .env.")
        return 1
    outcome = deliver("NeuraDesk test alert", "Alerts are working. You can ignore this message.")
    for channel, result in outcome.items():
        print(f"{channel}: {result}")
    return 0 if all(r == "sent" for r in outcome.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
