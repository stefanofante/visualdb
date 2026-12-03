"""Stable message keys, named formatting, and UI-language detection.

Windows display preferences use GetUserPreferredUILanguages (MUI_LANGUAGE_NAME):
https://learn.microsoft.com/windows/win32/api/winnls/nf-winnls-getuserpreferreduilanguages
macOS uses CFLocaleCopyPreferredLanguages, never the regional CFLocale:
https://developer.apple.com/documentation/corefoundation/cflocalecopypreferredlanguages()
"""

from __future__ import annotations

import ctypes
import json
import re
from html import escape, unescape
import sys
from contextvars import ContextVar
from functools import lru_cache
from importlib.resources import files
from string import Formatter
from typing import Any, Callable

LANGUAGES = {
    "en": "English",
    "it": "Italiano",
    "fr": "Français",
    "de": "Deutsch",
    "es": "Español",
    "pt": "Português",
}
_language = ContextVar("dbvisual_ui_language", default=None)
_resolver: Callable[[], str] | None = None


def language_from_primary(preferences) -> str:
    """Use the primary preference only; an unsupported primary means English."""
    if isinstance(preferences, str):
        preferences = [preferences]
    first = next(iter(preferences or []), "")
    if not isinstance(first, str):
        return "en"
    base = first.strip().replace("_", "-").split("-", 1)[0].lower()
    return base if base in LANGUAGES else "en"


def browser_languages(header: str | None) -> list[str]:
    """Return browser language preferences in quality order without falling back."""
    choices = []
    for index, value in enumerate((header or "").split(",")):
        name, _, options = value.strip().partition(";")
        if not name:
            continue
        try:
            quality = float(options.strip().removeprefix("q=")) if options else 1.0
        except ValueError:
            continue
        if 0 < quality <= 1:
            choices.append((-quality, index, name))
    return [name for _, _, name in sorted(choices)]


def windows_ui_languages(api=None) -> list[str]:
    """Read Windows UI language names, independently of regional formats."""
    api = api or ctypes.WinDLL("kernel32", use_last_error=True)
    count, size = ctypes.c_ulong(), ctypes.c_ulong()
    function = api.GetUserPreferredUILanguages
    if (
        not function(0x8, ctypes.byref(count), None, ctypes.byref(size))
        or not size.value
    ):
        return []
    buffer = ctypes.create_unicode_buffer(size.value)
    if not function(0x8, ctypes.byref(count), buffer, ctypes.byref(size)):
        return []
    return [value for value in buffer[: size.value].split("\0") if value]


def macos_ui_languages(library=None) -> list[str]:
    """Read the macOS UI language list through Core Foundation."""
    cf = library or ctypes.CDLL(
        "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation"
    )
    cf.CFLocaleCopyPreferredLanguages.restype = ctypes.c_void_p
    cf.CFArrayGetCount.argtypes, cf.CFArrayGetCount.restype = (
        [ctypes.c_void_p],
        ctypes.c_long,
    )
    cf.CFArrayGetValueAtIndex.argtypes = [ctypes.c_void_p, ctypes.c_long]
    cf.CFArrayGetValueAtIndex.restype = ctypes.c_void_p
    cf.CFStringGetCString.argtypes = [
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_long,
        ctypes.c_uint32,
    ]
    cf.CFStringGetCString.restype = ctypes.c_bool
    cf.CFRelease.argtypes = [ctypes.c_void_p]
    array = cf.CFLocaleCopyPreferredLanguages()
    if not array:
        return []
    try:
        result = []
        for index in range(cf.CFArrayGetCount(array)):
            value = cf.CFArrayGetValueAtIndex(array, index)
            buffer = ctypes.create_string_buffer(256)
            if cf.CFStringGetCString(value, buffer, len(buffer), 0x08000100):
                result.append(buffer.value.decode("utf-8"))
        return result
    finally:
        cf.CFRelease(array)


def system_ui_languages(platform: str | None = None) -> list[str]:
    try:
        if (platform or sys.platform) == "win32":
            return windows_ui_languages()
        if (platform or sys.platform) == "darwin":
            return macos_ui_languages()
    except (OSError, AttributeError, ValueError):
        pass
    return []


@lru_cache(maxsize=6)
def catalog(language: str) -> dict[str, str]:
    language = language if language in LANGUAGES else "en"
    path = files("dbvisual.locales").joinpath(language + ".json")
    try:
        messages = json.loads(path.read_text(encoding="utf-8-sig"))
        acoustic = files("editions.acustica").joinpath("locales", language + ".json")
        messages.update(json.loads(acoustic.read_text(encoding="utf-8")))
        return messages
    except FileNotFoundError:
        return {} if language != "en" else {}


def current_language() -> str:
    selected = _language.get()
    if selected in LANGUAGES:
        return selected
    if _resolver is not None:
        return _resolver()
    return "en"


def render_value(value, language: str):
    """Render only explicitly marked application text; plain user strings stay put."""
    if isinstance(value, Message):
        return value.render(language)
    if hasattr(value, "localized_html"):
        return value.localized_html(language)
    if isinstance(value, dict):
        return {
            key: item
            if key in {"rowData", "data", "model-value"}
            else render_value(item, language)
            for key, item in value.items()
        }
    if isinstance(value, (tuple, list)):
        return [render_value(item, language) for item in value]
    return value


class Message(str):
    """An immutable display string retaining its key and unmodified parameters."""

    def __new__(
        cls,
        key: str,
        parameters: dict[str, Any] | None = None,
        language: str | None = None,
    ):
        parameters = parameters or {}
        language = language or current_language()
        template = catalog(language).get(key, catalog("en").get(key, key))
        values = {
            name: render_value(value, language) for name, value in parameters.items()
        }
        content = template.format_map(values) if parameters else template
        result = super().__new__(cls, content)
        result.key, result.parameters = key, parameters
        return result

    def __str__(self):
        return self

    def __deepcopy__(self, memo):
        return self

    def __reduce__(self):
        return Message, (self.key, self.parameters)

    def render(self, language: str) -> str:
        return str.__str__(Message(self.key, self.parameters, language))

    def __add__(self, other):
        return Compound(self, other)

    def __radd__(self, other):
        return Compound(other, self)


class Compound(Message):
    """Keep translation markers through ordinary UI string concatenation."""

    def __new__(cls, *parts):
        result = str.__new__(cls, "".join(str(p) for p in parts))
        result.parts = parts
        return result

    def render(self, language):
        return "".join(str(render_value(p, language)) for p in self.parts)

    def __reduce__(self):
        return Compound, self.parts


def join_text(separator, values):
    parts = []
    for value in values:
        if parts:
            parts.append(separator)
        parts.append(value)
    return Compound(*parts)


def validation_message(error):
    """Present structured validator errors without translating field identifiers."""
    kind, context = error["type"], error.get("ctx", {})
    if kind == "value_error":
        nested = str(context.get("error", ""))
        if isinstance(nested, Message):
            return nested
        if nested in source_keys():
            return source_text(nested)
    aliases = {
        "missing": "required",
        "extra_forbidden": "extra",
        "json_invalid": "json",
        "string_type": "text",
        "int_type": "integer",
        "int_parsing": "integer",
        "float_type": "number",
        "float_parsing": "number",
        "finite_number": "number",
        "bool_type": "boolean",
        "bool_parsing": "boolean",
        "list_type": "list",
        "dict_type": "object",
        "model_type": "object",
        "literal_error": "choice",
        "date_parsing": "date",
        "date_from_datetime_parsing": "date",
        "datetime_parsing": "datetime",
        "datetime_from_date_parsing": "datetime",
    }
    key = aliases.get(kind, "invalid")
    return t(
        "validation.input_" + key,
        **({"expected": context.get("expected", "")} if key == "choice" else {}),
    )


# Inline markup belongs to the English manual. Locales can move it within
# a sentence, but cannot supply links, attributes, or executable markup.
_HELP_BLOCK = re.compile(
    r"(?P<open><(?P<tag>p|li|td|th|h[1-6]|a|summary|div)\b[^>]*>)"
    r"(?P<body>(?:(?!</?(?:div|p|ol|ul|li|table|tr|th|td|section|nav|aside|details|summary|h[1-6]|pre)\b).)*?)"
    r"(?P<close></(?P=tag)>)",
    re.S | re.I,
)
_HELP_INLINE = re.compile(r"(<code\b[^>]*>.*?</code>|<[^>]+>)", re.S | re.I)


def help_template(body):
    parts = _HELP_INLINE.split(body.strip())
    markup = {}
    chunks = []
    for index, part in enumerate(parts):
        if index % 2:
            name = f"tag{len(markup)}"
            markup[name] = part
            chunks.append("{" + name + "}")
        else:
            chunks.append(unescape(part).replace("{", "{{").replace("}", "}}"))
    return " ".join("".join(chunks).split()), markup


class HelpHTML(str):
    """Render one complete translated manual block at a time."""

    def localized_html(self, language):
        if language == "en":
            return str(self)
        translations = catalog(language)

        def render(match):
            body = match["body"]
            template, markup = help_template(body)
            key = source_keys().get(template)
            if not key or key not in translations:
                return match[0]
            text = escape(translations[key], quote=False).format_map(markup)
            return match["open"] + text + match["close"]

        return _HELP_BLOCK.sub(render, self)


def t(key: str, /, **parameters) -> Message:
    return Message(key, parameters)


def placeholders(text: str) -> set[str]:
    return {field for _, field, _, _ in Formatter().parse(text) if field is not None}


def check_catalogs() -> list[str]:
    errors = []
    english = catalog("en")
    for language in LANGUAGES:
        translated = catalog(language)
        for key in sorted(english.keys() - translated.keys()):
            errors.append(f"{language}: missing key {key}")
        for key in sorted(translated.keys() - english.keys()):
            errors.append(f"{language}: unexpected key {key}")
        for key in english.keys() & translated.keys():
            try:
                expected, actual = (
                    placeholders(english[key]),
                    placeholders(translated[key]),
                )
                if expected != actual:
                    errors.append(
                        f"{language}: {key}: placeholders {sorted(actual)} differ from {sorted(expected)}"
                    )
            except ValueError as exc:
                errors.append(f"{language}: {key}: {exc}")
    return errors


def source_text(english: str, /, **parameters) -> Message:
    """Resolve an explicitly marked source message to its stable catalog key."""
    key = source_keys().get(english)
    if key is None:
        raise KeyError(f"Application text is missing a stable catalog key: {english!r}")
    return t(key, **parameters)


@lru_cache(maxsize=1)
def source_keys():
    return {value: key for key, value in catalog("en").items() if not key.startswith("acustica.")}
