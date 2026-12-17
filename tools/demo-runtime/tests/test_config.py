from __future__ import annotations

from cap_demo_runtime.config import Settings


def test_demo_core_http_flag_is_parsed_separately_from_required_text_settings(
    monkeypatch,
) -> None:
    monkeypatch.setenv("CAP_PG_DSN", "postgresql://twin@postgres/cap")
    monkeypatch.setenv("CAP_CORE_ALLOW_INSECURE_HTTP", "1")

    settings = Settings.from_env()

    assert settings.core_allow_insecure_http is True
    assert settings.core_url == "http://demo-core:8081"
