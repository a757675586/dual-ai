"""Security kernel tests: channel locks, secret blocking/redaction, containment, and HUD origin guards."""
from __future__ import annotations

from pathlib import Path
import pytest

from dual_ai.security import (
    SecurityError,
    build_safe_env,
    compute_provider_fingerprint,
    contains_secret,
    is_safe_local_host,
    is_safe_local_origin,
    load_safe_materials,
    redact_obj,
    redact_secrets,
    validate_endpoint,
    verify_provider_binding,
    write_provider_binding,
)


def test_secret_detection_and_redaction():
    sample = "Authorization: Bearer supersecret_token_123456 and sk-abcdefghijklmnopqrstuvwx"
    assert contains_secret(sample) is True
    cleaned = redact_secrets(sample)
    assert "supersecret_token_123456" not in cleaned
    assert "sk-abcdefghijklmnopqrstuvwx" not in cleaned
    assert "[REDACTED]" in cleaned

    nested = redact_obj({"api_key": "raw-secret", "api_key_env": "OPENAI_API_KEY", "note": sample})
    assert nested["api_key"] == "[REDACTED]"
    assert nested["api_key_env"] == "OPENAI_API_KEY"
    assert "supersecret_token_123456" not in nested["note"]


def test_load_safe_materials_blocks_traversal_secrets_private_and_binary(tmp_path: Path):
    good = tmp_path / "app.py"
    good.write_text("def add(a, b):\n    return a + b\n", encoding="utf-8", newline="\n")
    loaded = load_safe_materials(["app.py"], "review add", root=tmp_path)
    assert loaded == {"app.py": "def add(a, b):\n    return a + b\n"}

    # Path traversal blocked
    with pytest.raises(SecurityError):
        load_safe_materials(["../outside.txt"], "check", root=tmp_path)

    # Private file blocked
    env_file = tmp_path / ".env"
    env_file.write_text("FOO=bar\n", encoding="utf-8")
    with pytest.raises(SecurityError):
        load_safe_materials([".env"], "check", root=tmp_path)

    # Binary file blocked
    bin_file = tmp_path / "img.bin"
    bin_file.write_bytes(b"\x00\x01\x02hello")
    with pytest.raises(SecurityError):
        load_safe_materials(["img.bin"], "check", root=tmp_path)

    # Secret inside source file blocked
    leak = tmp_path / "leak.py"
    leak.write_text('API_KEY = "sk-1234567890abcdefghijklmnop"\n', encoding="utf-8")
    with pytest.raises(SecurityError):
        load_safe_materials(["leak.py"], "check", root=tmp_path)


def test_endpoint_validation_enforces_https_remote_and_allows_loopback_http():
    assert validate_endpoint("https://api.example.com/v1").hostname == "api.example.com"
    assert validate_endpoint("http://127.0.0.1:11434/v1").hostname == "127.0.0.1"
    assert validate_endpoint("http://localhost:3425/v1").hostname == "localhost"

    with pytest.raises(SecurityError):
        validate_endpoint("http://remote.example.com/v1")
    with pytest.raises(SecurityError):
        validate_endpoint("https://user:pass@api.example.com/v1")
    with pytest.raises(SecurityError):
        validate_endpoint("https://api.example.com/v1?api_key=abc")


def test_provider_fingerprint_locks_endpoint_but_allows_model_switch(tmp_path: Path):
    binding = tmp_path / "relay.sha256"
    settings = {"kind": "openai_compat", "base_url": "https://relay.example.com/v1", "api_key_env": "MY_KEY"}
    # Missing binding MUST fail when require_binding=True
    with pytest.raises(SecurityError):
        verify_provider_binding(binding, "my-relay", settings, require_binding=True)
    # Corrupt binding MUST fail
    binding.write_text("not-a-valid-sha256\n", encoding="ascii")
    with pytest.raises(SecurityError):
        verify_provider_binding(binding, "my-relay", settings, require_binding=True)

    fp = write_provider_binding(binding, "my-relay", settings)
    assert fp == compute_provider_fingerprint("my-relay", settings)
    # Same provider & endpoint passes
    verify_provider_binding(binding, "my-relay", settings, require_binding=True)
    # Tampered endpoint MUST fail
    tampered = {**settings, "base_url": "https://evil.example.com/v1"}
    with pytest.raises(SecurityError):
        verify_provider_binding(binding, "my-relay", tampered, require_binding=True)


def test_build_safe_env_strips_unrelated_secrets_and_proxy_creds(monkeypatch):
    monkeypatch.setenv("UNRELATED_SECRET_TOKEN", "do-not-leak")
    monkeypatch.setenv("ALLOWED_CUSTOM_KEY", "ok")
    monkeypatch.setenv("HTTPS_PROXY", "http://alice:superpass@proxy.local:8080")
    env = build_safe_env(pass_env_keys=("ALLOWED_CUSTOM_KEY",))
    assert env["DUAL_AI_WORKER"] == "1"
    assert "UNRELATED_SECRET_TOKEN" not in env
    assert "HTTPS_PROXY" not in env
    assert env["ALLOWED_CUSTOM_KEY"] == "ok"
    env_proxy = build_safe_env(allow_proxy=True)
    assert env_proxy["HTTPS_PROXY"] == "http://proxy.local:8080"
    assert "superpass" not in env_proxy["HTTPS_PROXY"]


def test_hud_local_host_and_origin_guards():
    assert is_safe_local_host("127.0.0.1:4299") is True
    assert is_safe_local_host("localhost:4299") is True
    assert is_safe_local_host("evil.com:4299") is False
    assert is_safe_local_origin("http://127.0.0.1:4299") is True
    assert is_safe_local_origin("") is True
    assert is_safe_local_origin("null") is False
    assert is_safe_local_origin("https://attacker.example") is False
