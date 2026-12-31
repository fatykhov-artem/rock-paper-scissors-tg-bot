from __future__ import annotations

import re
import sys
from collections.abc import Iterable, Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKIP_DIRS = frozenset(
    {
        ".git",
        ".venv",
        "venv",
        "__pycache__",
        ".pytest_cache",
        ".ruff_cache",
        ".mypy_cache",
        "node_modules",
        ".ai",
        ".opencode",
        ".superpowers",
        ".worktrees",
        ".idea",
        ".vscode",
    }
)
FORBIDDEN_SUFFIXES = frozenset({".pem", ".key", ".p12", ".pfx"})
RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "telegram_bot_token",
        re.compile(r"(?<!\d)[0-9]{5,}:[A-Za-z0-9_-]{25,}(?![A-Za-z0-9_-])"),
    ),
    (
        "private_key",
        re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH )?PRIVATE KEY-----"),
    ),
    (
        "aws_access_key",
        re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    ),
)


def _is_forbidden_secret_file(path: Path) -> bool:
    if path.name == ".env":
        return True
    return path.suffix.lower() in FORBIDDEN_SUFFIXES


def iter_files(root: Path) -> Iterator[Path]:
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        if any(part in SKIP_DIRS for part in path.relative_to(root).parts):
            continue
        if path.resolve() == Path(__file__).resolve():
            continue
        yield path


def scan_text(text: str) -> list[tuple[int, str]]:
    findings: list[tuple[int, str]] = []
    for line_number, line in enumerate(text.splitlines(), start=1):
        for rule_name, pattern in RULES:
            if pattern.search(line):
                findings.append((line_number, rule_name))
    return findings


def scan_directory(root: Path) -> list[str]:
    findings: list[str] = []
    for path in iter_files(root):
        relative = path.relative_to(root).as_posix()
        if _is_forbidden_secret_file(path):
            findings.append(f"{relative}: forbidden_secret_file")
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError, OSError:
            continue
        for line_number, rule_name in scan_text(text):
            findings.append(f"{relative}:{line_number}: {rule_name}")
    return findings


def main(arguments: Iterable[str] = ()) -> int:
    args = list(arguments)
    root = Path(args[0]).resolve() if args else ROOT
    findings = scan_directory(root)
    if findings:
        print("Potential secrets detected:", file=sys.stderr)
        for finding in findings:
            print(f"  {finding}", file=sys.stderr)
        return 1
    print("No secrets detected")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
