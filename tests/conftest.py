from __future__ import annotations

import os
from datetime import date

import pytest

os.environ["STUDIO_TESTING"] = "1"

from studio.db import make_engine, make_session_factory  # noqa: E402
from studio.hashing import sha256_text  # noqa: E402
from studio.inbox import import_topics  # noqa: E402
from studio.models import Base  # noqa: E402


@pytest.fixture
def session(tmp_path):
    engine = make_engine(f"sqlite:///{tmp_path/'t.db'}")
    Base.metadata.create_all(engine)
    s = make_session_factory(engine)()
    yield s
    s.close()


def brief(name="Nirma ki kahani", rank=1, **kw):
    b = {
        "topic": name, "category": "brands", "rank": rank, "title_hi": "निरमा की कहानी",
        "angle": "A detergent sold door to door beat a multinational",
        "hook": "1969 में एक सरकारी कर्मचारी ने साइकिल पर डिटर्जेंट बेचना शुरू किया।",
        "facts": [{"text": "Founded 1969", "source_url": "https://example.org/source"}],
        "confidence": "medium",
    }
    b.update(kw)
    return b


@pytest.fixture
def project(session):
    [p] = import_topics(session, date(2026, 12, 8), {"topics": [brief()]})
    session.commit()
    return p
