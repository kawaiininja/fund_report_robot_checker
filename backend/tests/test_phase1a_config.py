from app.core.config import Settings


def test_integration_settings_defaults(monkeypatch):
    for key in ("SERVER_ZERO_LLM_MODE", "ALLOW_SELF_SERVICE_API_KEYS", "INTEGRATION_WEB_BASE_URL"):
        monkeypatch.delenv(key, raising=False)
    settings = Settings(_env_file=None, JWT_SECRET="test-secret", APP_DEBUG=False)
    assert settings.SERVER_ZERO_LLM_MODE is False
    assert settings.ALLOW_SELF_SERVICE_API_KEYS is False
    assert settings.INTEGRATION_WEB_BASE_URL == ""


def test_zero_llm_boolean_ignores_configured_llm_key():
    settings = Settings(
        _env_file=None,
        JWT_SECRET="test-secret",
        SERVER_ZERO_LLM_MODE="true",
        LLM_API_KEY="sk-configured-but-must-be-ignored",
        APP_DEBUG=True,
    )
    assert settings.SERVER_ZERO_LLM_MODE is True
    assert settings.LLM_API_KEY == "sk-configured-but-must-be-ignored"
