import os

os.environ.update({"LLM_PROVIDER": "none", "GEMINI_API_KEY": "", "OPENAI_API_KEY": "", "EMAIL_PROVIDER": "fake", "CALENDAR_PROVIDER": "fake",
                   "WORKER_ENABLED": "false", "SCHEDULE_ENABLED": "false", "HUNTER_API_KEY": "test-hunter",
                   "SERPER_API_KEY": "", "SENDER_NAME": "Test Sender", "DATABASE_URL": "sqlite://"})

import pytest

from app import db, llm, timeutil, tools


@pytest.fixture(autouse=True)
def fresh(tmp_path):
    db.reset_db(f"sqlite:///{tmp_path / 't.db'}")
    llm.set_fake(None)
    timeutil.set_now(None)
    tools.SLEEP = lambda s: None
    yield
    llm.set_fake(None)
    timeutil.set_now(None)
