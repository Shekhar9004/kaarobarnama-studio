"""Claude Code status line command that also saves plan usage for the usage guard.

Claude Code sends JSON on stdin; on Pro and Max plans it includes
rate_limits.five_hour.used_percentage and rate_limits.seven_day.used_percentage.
This script writes them to data/claude_usage.json with a timestamp and prints a
short status line.

Add to ~/.claude/settings.json:
  "statusLine": {"type": "command",
                 "command": "python \"D:/z fun/Daily-Shorts-reels/scripts/claude_statusline.py\""}
"""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "data" / "claude_usage.json"


def main() -> None:
    try:
        data = json.load(sys.stdin)
    except json.JSONDecodeError:
        print("usage: n/a")
        return
    limits = data.get("rate_limits") or {}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    tmp = OUT.with_suffix(".tmp")
    tmp.write_text(json.dumps({"saved_at": datetime.now(timezone.utc).isoformat(),
                               "rate_limits": limits}), encoding="utf-8")
    tmp.replace(OUT)
    parts = []
    for label, key in (("5h", "five_hour"), ("week", "seven_day")):
        pct = (limits.get(key) or {}).get("used_percentage")
        parts.append(f"{label} {pct:.0f}%" if isinstance(pct, (int, float)) else f"{label} n/a")
    print("Claude " + " | ".join(parts))


if __name__ == "__main__":
    main()
