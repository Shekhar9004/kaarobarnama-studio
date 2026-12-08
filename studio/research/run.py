"""Command line entry for a research collection run (cloud task or desktop).

    python -m studio.research.run collect   --out inbox/2026-12-08/research.json
    python -m studio.research.run snapshot  --research inbox/2026-12-08/research.json

Needs YOUTUBE_API_KEY in the environment. Never prints the key.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from .collect import collect, resnapshot
from .youtube_api import FileQuotaLedger, YouTubeResearchClient, urllib_transport


def _client(ledger_path: Path) -> YouTubeResearchClient:
    key = os.environ.get("YOUTUBE_API_KEY", "")
    if not key:
        sys.exit("YOUTUBE_API_KEY is not set; nothing was collected")
    return YouTubeResearchClient(urllib_transport(key), FileQuotaLedger(ledger_path),
                                 lambda: datetime.now(timezone.utc))


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser()
    p.add_argument("cmd", choices=["collect", "snapshot"])
    p.add_argument("--out")
    p.add_argument("--research")
    p.add_argument("--ledger", default="data/quota_ledger.json")
    a = p.parse_args(argv)
    client = _client(Path(a.ledger))
    if a.cmd == "collect":
        today = datetime.now(ZoneInfo("Asia/Kolkata")).date()
        data = collect(client, today)
        out = Path(a.out or f"inbox/{today.isoformat()}/research.json")
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"{len(data['videos'])} videos, errors: {len(data['errors'])}, complete: {data['complete']}")
    else:
        path = Path(a.research)
        data = json.loads(path.read_text(encoding="utf-8"))
        ids = [v["external_id"] for v in data["videos"]]
        data.setdefault("snapshots", []).extend(resnapshot(client, ids))
        path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"second snapshot for {len(ids)} videos")


if __name__ == "__main__":
    main()
