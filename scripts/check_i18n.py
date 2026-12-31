from __future__ import annotations

import gettext
import io
import re
import string
import sys
from pathlib import Path

from babel.messages.extract import extract_from_dir
from babel.messages.mofile import write_mo
from babel.messages.pofile import read_po

ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from rps_bot.language_codes import SUPPORTED_LANGUAGES  # noqa: E402

SOURCE_DIR = SRC_DIR / "rps_bot"
LOCALES_DIR = SOURCE_DIR / "locales"
POT_PATH = LOCALES_DIR / "messages.pot"
TAG_RE = re.compile(r"</?(?:b|i|code)>")


def extract_source_messages() -> set[str | tuple[str, str]]:
    keywords = {"t": (1,), "tn": (1, 2), "N_": (1,)}
    options = {"**.py": {"encoding": "utf-8"}}
    messages: set[str | tuple[str, str]] = set()
    for _filename, _lineno, message, _comments, _context in extract_from_dir(
        SOURCE_DIR,
        method_map=[("**.py", "python")],
        options_map=options,
        keywords=keywords,
    ):
        if isinstance(message, tuple):
            messages.add((message[0], message[1]))
        else:
            messages.add(message)
    return messages


def _placeholders(text: str) -> set[str]:
    fields: set[str] = set()
    for _literal, field, _format, _conversion in string.Formatter().parse(text):
        if field is None:
            continue
        root = field.split(".", maxsplit=1)[0].split("[", maxsplit=1)[0]
        if root:
            fields.add(root)
    return fields


def _tags(text: str) -> list[str]:
    return sorted(TAG_RE.findall(text))


def _message_strings(message) -> list[str]:
    if isinstance(message.string, tuple):
        return list(message.string)
    return [message.string]


def _plural_count(catalog) -> int:
    forms = catalog.plural_forms
    match = re.search(r"nplurals\s*=\s*(\d+)", forms or "")
    return int(match.group(1)) if match else 0


def _check_compiled_catalog(
    locale: str,
    entries: dict,
    expected: set[str | tuple[str, str]],
    mo_path: Path,
    compiled_po: gettext.GNUTranslations,
) -> list[str]:
    errors: list[str] = []
    if not mo_path.exists():
        return errors
    try:
        with mo_path.open("rb") as fp:
            mo = gettext.GNUTranslations(fp)
    except Exception as exc:
        return [f"{locale}: failed to read compiled catalog: {exc}"]
    plural_counts = (0, 1, 2, 5, 11, 21)
    for message_id in expected:
        if isinstance(message_id, tuple):
            singular_id, plural_id = message_id
            for count in plural_counts:
                if mo.ngettext(singular_id, plural_id, count) != compiled_po.ngettext(
                    singular_id,
                    plural_id,
                    count,
                ):
                    errors.append(f"{locale}: compiled .mo is out of date for {message_id!r}")
                    break
        else:
            if mo.gettext(message_id) != compiled_po.gettext(message_id):
                errors.append(f"{locale}: compiled .mo is out of date for {message_id!r}")
                break
    del entries
    return errors


def check_pot(expected: set[str | tuple[str, str]]) -> list[str]:
    errors: list[str] = []
    if not POT_PATH.exists():
        return [f"missing POT template: {POT_PATH}"]
    with POT_PATH.open(encoding="utf-8") as fp:
        pot = read_po(fp)
    pot_ids = {message.id for message in pot if message.id}
    missing = expected - pot_ids
    if missing:
        errors.append(
            "POT is out of date; missing message ids: "
            + ", ".join(sorted(repr(item) for item in missing)[:10])
        )
    return errors


def check_locale(
    locale: str,
    expected: set[str | tuple[str, str]],
) -> list[str]:
    errors: list[str] = []
    po_path = LOCALES_DIR / locale / "LC_MESSAGES" / "messages.po"
    mo_path = po_path.with_suffix(".mo")
    if not po_path.exists():
        return [f"{locale}: missing catalog {po_path}"]
    if not mo_path.exists():
        errors.append(f"{locale}: missing compiled catalog {mo_path}")
    with po_path.open(encoding="utf-8") as fp:
        catalog = read_po(fp)
    entries = {message.id: message for message in catalog if message.id}
    missing = expected - set(entries)
    if missing:
        errors.append(
            f"{locale}: missing translations for "
            + ", ".join(sorted(repr(item) for item in missing)[:10])
        )
    expected_plural_forms = _plural_count(catalog)
    for message_id in sorted(expected, key=repr):
        message = entries.get(message_id)
        if message is None:
            continue
        if message.fuzzy:
            errors.append(f"{locale}: fuzzy/unconfirmed translation: {message_id!r}")
        strings = _message_strings(message)
        if not strings or any(not item for item in strings):
            errors.append(f"{locale}: empty translation: {message_id!r}")
            continue
        if isinstance(message_id, tuple):
            singular_id, plural_id = message_id
            if not message.pluralizable:
                errors.append(f"{locale}: expected plural entry: {message_id!r}")
                continue
            if expected_plural_forms and len(strings) != expected_plural_forms:
                errors.append(
                    f"{locale}: expected {expected_plural_forms} plural forms for "
                    f"{message_id!r}, got {len(strings)}"
                )
            source_fields = _placeholders(singular_id) | _placeholders(plural_id)
        else:
            singular_id = message_id
            source_fields = _placeholders(message_id)
        for value in strings:
            if _placeholders(value) != source_fields:
                errors.append(
                    f"{locale}: placeholder mismatch for {message_id!r}: "
                    f"expected {sorted(source_fields)}, got {sorted(_placeholders(value))}"
                )
            if _tags(value) != _tags(singular_id if isinstance(message_id, str) else message_id[0]):
                errors.append(f"{locale}: HTML tag mismatch for {message_id!r}")
        # Verify PO compiles cleanly to MO and reads back.
        buffer = io.BytesIO()
        try:
            write_mo(buffer, catalog)
            buffer.seek(0)
            translations = gettext.GNUTranslations(buffer)
        except Exception as exc:  # pragma: no cover - defensive diagnostic
            errors.append(f"{locale}: catalog compile failed: {exc}")
            return errors
        expected_text = strings[0]
        actual_text = translations.gettext(singular_id)
        if actual_text != expected_text:
            errors.append(f"{locale}: compiled translation mismatch for {message_id!r}")
        if isinstance(message_id, tuple):
            for count in (0, 1, 2, 5, 11, 21):
                actual = translations.ngettext(singular_id, message_id[1], count)
                if not actual or actual not in strings:
                    errors.append(f"{locale}: invalid plural translation for {message_id!r}")
                    break
        del singular_id
        del expected_text
    if mo_path.exists():
        buffer = io.BytesIO()
        write_mo(buffer, catalog)
        buffer.seek(0)
        compiled = gettext.GNUTranslations(buffer)
        errors.extend(_check_compiled_catalog(locale, entries, expected, mo_path, compiled))
    return errors


def main() -> int:
    expected = extract_source_messages()
    errors: list[str] = []
    errors.extend(check_pot(expected))
    for locale in SUPPORTED_LANGUAGES:
        errors.extend(check_locale(locale, expected))
    if errors:
        print("Translation check failed:", file=sys.stderr)
        for error in errors:
            print(f"  {error}", file=sys.stderr)
        return 1
    locales = ",".join(SUPPORTED_LANGUAGES)
    print(f"Translation check passed: {len(expected)} message ids, locales={locales}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
