"""Redact a known personal name from user-facing display text."""

from __future__ import annotations

import re

_NAME = "".join(chr(codepoint) for codepoint in (0x4EE3, 0x5B87, 0x9E4F))
_CHINESE_NAME = re.compile(
    r"[\s\u200b\u200c\u200d·._-]*".join(re.escape(character) for character in _NAME),
    re.IGNORECASE,
)
_PINYIN_NAME = re.compile(
    r"\bdai[\s._-]*yu[\s._-]*peng\d*\b|\bdai[\s._-]*yupeng\d*\b",
    re.IGNORECASE,
)
_EMAIL = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.IGNORECASE)
_MOBILE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
_CONTACT_CHECK = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b|(?<!\d)1[3-9]\d{9}(?!\d)", re.IGNORECASE)
_PROFILE = re.compile(
    r"\b(?:https?://)?(?:www\.)?(?:github\.com|gitlab\.com|gitee\.com)/[A-Z0-9_.-]+/?",
    re.IGNORECASE,
)


def redact_display_text(value: str) -> str:
    """Replace the personal name and common pinyin forms without changing stored data."""

    contains_contact = _CONTACT_CHECK.search(value) is not None
    redacted = _EMAIL.sub("邮箱已隐藏", value)
    redacted = _MOBILE.sub("手机号已隐藏", redacted)
    redacted = _PINYIN_NAME.sub("已隐藏", _CHINESE_NAME.sub("已隐藏", redacted))
    if contains_contact:
        redacted = _PROFILE.sub("个人主页已隐藏", redacted)
    return redacted


def redact_display_payload(value: object) -> object:
    """Return a display-safe copy of a JSON-like value."""

    if isinstance(value, str):
        return redact_display_text(value)
    if isinstance(value, dict):
        return {key: redact_display_payload(item) for key, item in value.items()}
    if isinstance(value, list):
        return [redact_display_payload(item) for item in value]
    return value
