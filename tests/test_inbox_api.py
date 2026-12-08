from __future__ import annotations

import json
from datetime import date

import pytest
from fastapi.testclient import TestClient

from studio.api.app import create_app
from studio.config import Settings
from studio.db import make_engine, make_session_factory
from studio.inbox import InboxError, import_day, import_topics
from studio.models import Base, Project
from tests.conftest import brief


def test_fact_without_source_is_rejected(session):
    with pytest.raises(InboxError):
        import_topics(session, date(2026, 12, 8),
                      {"topics": [brief(facts=[{"text": "₹1,000 crore revenue"}])]})


def test_import_is_idempotent(session, tmp_path):
    day = date(2026, 12, 8)
    folder = tmp_path / day.isoformat()
    (folder / "scripts").mkdir(parents=True)
    (folder / "topics.json").write_text(json.dumps({"topics": [brief(), brief("Amul", rank=2)]}))
    (folder / "scripts" / "a.json").write_text(json.dumps({
        "project_slug": "2026-12-08-nirma-ki-kahani", "text_hi": "स्क्रिप्ट",
        "scenes": [{"narration": "स्क्रिप्ट", "tone": "calm"}]}))
    assert import_day(session, tmp_path, day) == {"research_videos": 0, "topics": 2, "scripts": 1}
    import_day(session, tmp_path, day)
    assert session.query(Project).count() == 2


def test_api_decision_flow(tmp_path):
    engine = make_engine(f"sqlite:///{tmp_path/'api.db'}")
    Base.metadata.create_all(engine)
    factory = make_session_factory(engine)
    with factory() as s:
        import_topics(s, date(2026, 12, 8), {"topics": [brief()]})
        s.commit()
    app = create_app(Settings(_env_file=None, dashboard_password="pw"), factory)
    c = TestClient(app)
    assert c.get("/health").json()["publishing_enabled"] is False
    assert c.get("/projects").status_code == 401
    h = {"X-Dashboard-Password": "pw"}
    [p] = c.get("/projects", headers=h).json()
    gates = c.get(f"/projects/{p['id']}/gates", headers=h).json()
    sha = gates[0]["sha256"]
    r = c.post(f"/projects/{p['id']}/decisions", headers=h,
               json={"stage": "script", "decision": "approved", "reviewed_sha256": sha})
    assert r.status_code == 409
    r = c.post(f"/projects/{p['id']}/decisions", headers=h,
               json={"stage": "topic", "decision": "approved", "reviewed_sha256": sha})
    assert r.status_code == 200 and r.json()["state"] == "script_generating"
