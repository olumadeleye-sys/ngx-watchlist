"""Phone push notifications through ntfy.sh (free app for iPhone and Android)."""
import os

import requests


def push(title, message, priority="high", tags="chart_with_downwards_trend", click=None):
    topic = os.environ.get("NTFY_TOPIC", "").strip()
    if not topic:
        print("NTFY_TOPIC is not set - printing the alert instead:\n", title, "\n", message)
        return False
    server = os.environ.get("NTFY_SERVER", "https://ntfy.sh").rstrip("/")
    headers = {
        "Title": title.encode("utf-8"),
        "Priority": priority,
        "Tags": tags,
    }
    if click:
        headers["Click"] = click
    r = requests.post(f"{server}/{topic}", data=message.encode("utf-8"), headers=headers, timeout=30)
    r.raise_for_status()
    return True
