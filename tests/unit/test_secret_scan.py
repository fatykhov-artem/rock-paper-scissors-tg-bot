from __future__ import annotations

from pathlib import Path

from scripts.check_secrets import main, scan_directory, scan_text


def _fake_bot_token() -> str:
    return "123456:" + "A" * 30


def _fake_private_key() -> str:
    return "-----BEGIN " + "PRIVATE KEY-----"


def test_secret_scan_detects_token_and_private_key_patterns() -> None:
    assert scan_text(f"token = {_fake_bot_token()}") == [(1, "telegram_bot_token")]
    findings = scan_text(_fake_private_key())
    assert findings == [(1, "private_key")]
    fake_aws_key = "AKIA" + "A" * 16
    assert scan_text(f"aws={fake_aws_key}") == [(1, "aws_access_key")]
    assert scan_text("BOT_TOKEN=123456:TEST_TOKEN") == []


def test_secret_scan_directory_flags_secret_files_and_patterns(tmp_path: Path) -> None:
    (tmp_path / "safe.txt").write_text("nothing secret here", encoding="utf-8")
    (tmp_path / "leak.txt").write_text(
        f"token: {_fake_bot_token()}",
        encoding="utf-8",
    )
    (tmp_path / ".env").write_text("placeholder", encoding="utf-8")
    (tmp_path / "key.pem").write_text("placeholder", encoding="utf-8")
    (tmp_path / "key.key").write_text("placeholder", encoding="utf-8")

    findings = scan_directory(tmp_path)

    assert "leak.txt:1: telegram_bot_token" in findings
    assert ".env: forbidden_secret_file" in findings
    assert "key.pem: forbidden_secret_file" in findings
    assert "key.key: forbidden_secret_file" in findings
    assert not any(finding.startswith("safe.txt") for finding in findings)
    assert main([str(tmp_path)]) == 1


def test_secret_scan_main_returns_zero_for_clean_directory(
    tmp_path: Path,
    capsys,
) -> None:
    (tmp_path / "safe.txt").write_text("clean", encoding="utf-8")
    assert main([str(tmp_path)]) == 0
    assert "No secrets detected" in capsys.readouterr().out
