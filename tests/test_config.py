import os

from app import config


def test_env_file_comments_and_blanks(tmp_path, monkeypatch):
    for k in ("DATABASE_URL", "GEMINI_API_KEY", "SENDER_TITLE", "LLM_MODEL"):
        monkeypatch.delenv(k, raising=False)
    (tmp_path / ".env").write_text("DATABASE_URL=     # Neon string\nGEMINI_API_KEY=abc#1   # from AI Studio\nSENDER_TITLE=Growth, Sprinto\nLLM_MODEL=\n")
    monkeypatch.setattr(config, "ROOT", tmp_path)
    before = dict(os.environ)
    try:
        config._load_dotenv()
        s = config.Settings()
        assert s.database_url.startswith("sqlite") and s.gemini_api_key == "abc#1" and s.sender_title == "Growth, Sprinto" and s.llm_model == "gemini-2.5-flash"
    finally:
        os.environ.clear()
        os.environ.update(before)
