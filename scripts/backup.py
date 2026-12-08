"""Nightly backup: consistent SQLite copy plus a media manifest. Keeps 14 days.

Restore: stop the app, copy backups/<stamp>/studio.db to data/studio.db, start the app.
"""
import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from studio.config import get_settings  # noqa: E402
from studio.hashing import sha256_file  # noqa: E402


def main(keep: int = 14) -> Path:
    s = get_settings()
    db_path = Path(s.database_url.removeprefix("sqlite:///"))
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    dest = s.backup_dir / stamp
    dest.mkdir(parents=True, exist_ok=True)
    src = sqlite3.connect(db_path)
    dst = sqlite3.connect(dest / "studio.db")
    with dst:
        src.backup(dst)
    src.close()
    dst.close()
    manifest = {str(p.relative_to(s.media_dir)): sha256_file(p)
                for p in sorted(s.media_dir.rglob("*")) if p.is_file()} if s.media_dir.exists() else {}
    (dest / "media_manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    old = sorted(p for p in s.backup_dir.iterdir() if p.is_dir())[:-keep]
    for p in old:
        for f in p.iterdir():
            f.unlink()
        p.rmdir()
    print(f"backup written to {dest}")
    return dest


if __name__ == "__main__":
    main()
