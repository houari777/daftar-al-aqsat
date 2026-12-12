"""Protection against spreadsheet formula injection in Excel exports.

User-entered text (customer/product names, notes, references, ...) must never
be interpreted as a formula when an exported workbook is opened.  Following
OWASP guidance, a text cell whose first meaningful character is one of
``=``, ``+``, ``-``, ``@``, ``|`` or ``%`` is prefixed with an apostrophe so
spreadsheet applications display it as literal text.  Leading spaces, tabs
and carriage returns are ignored while checking, because spreadsheet
applications may skip them before deciding that a cell is a formula.

Non-text values (numbers, dates, ``None``) are returned unchanged, so
negative amounts stay numeric.
"""
from __future__ import annotations

from collections.abc import Iterable
from typing import Any

_DANGEROUS_PREFIXES = ("=", "+", "-", "@", "|", "%")
_LEADING_IGNORED = " \t\r\n"


def safe_excel_value(value: Any) -> Any:
    """Return ``value`` made safe to write into an Excel cell."""
    if not isinstance(value, str):
        return value
    stripped = value.lstrip(_LEADING_IGNORED)
    if stripped.startswith(_DANGEROUS_PREFIXES):
        return "'" + value
    return value


def safe_excel_row(row: Iterable[Any]) -> list[Any]:
    """Return a row with every cell passed through :func:`safe_excel_value`."""
    return [safe_excel_value(value) for value in row]
