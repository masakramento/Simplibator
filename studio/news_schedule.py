"""A daily local check. No Telegram inbox reader and no model or agent queue."""
from datetime import datetime, timedelta
from pathlib import Path
import os
import sys
import threading
import time


def due(now, previous):
    return now.hour >= 10 and (previous is None or now.date() > previous)


def seconds_until_check(now):
    today = now.replace(hour=10, minute=0, second=0, microsecond=0)
    target = today if today > now else today + timedelta(days=1)
    # Recheck the local clock after suspend and timezone changes. No network here.
    return max(1, min(600, (target - now).total_seconds()))


def once(workspace):
    if os.path.lexists(Path(workspace) / "recovery.json"):
        return "off"
    from studio_news import tick
    return tick(Path(workspace))["state"]


def start_daily(workspace):
    def worker():
        previous = None
        while True:
            now = datetime.now()
            if due(now, previous):
                previous = now.date()
                try:
                    once(workspace)
                except Exception:
                    print("Studio news was unavailable.", file=sys.stderr, flush=True)
            time.sleep(seconds_until_check(datetime.now()))
    threading.Thread(target=worker, daemon=True, name="studio-news-daily").start()


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    if len(sys.argv) != 2 or not Path(sys.argv[1]).is_absolute() or not (Path(sys.argv[1]) / "index.sqlite3").is_file():
        raise SystemExit(2)
    if datetime.now().hour < 10:
        raise SystemExit(0)
    try:
        state = once(Path(sys.argv[1]))
    except Exception:
        raise SystemExit(1) from None
    raise SystemExit(int(state in ("uncertain", "unavailable")))
