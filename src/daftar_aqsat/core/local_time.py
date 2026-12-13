"""Africa/Algiers business time and date validation.

All business timestamps stored by the application are naive local strings in
Africa/Algiers time (``YYYY-MM-DD HH:MM:SS``).  Algeria has observed UTC+1
without daylight-saving changes since 1981; ``ZoneInfo`` is used when the
platform provides tzdata, with a fixed UTC+1 fallback so the offline Windows
build never depends on a network download or an extra package.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone

try:  # pragma: no cover - availability depends on the platform
    from zoneinfo import ZoneInfo

    ALGIERS_TZ = ZoneInfo("Africa/Algiers")
except Exception:  # pragma: no cover
    ALGIERS_TZ = timezone(timedelta(hours=1), "Africa/Algiers")

MIN_BUSINESS_DATE = date(2000, 1, 1)
PAYMENT_METHODS = {"cash", "bank_transfer", "cheque", "other", "postal_deduction"}


def local_now() -> datetime:
    """Current Africa/Algiers time as a naive datetime for storage."""
    return datetime.now(ALGIERS_TZ).replace(tzinfo=None)


def local_today() -> date:
    return local_now().date()


def local_now_str() -> str:
    return local_now().strftime("%Y-%m-%d %H:%M:%S")


def validate_payment_method(method: str) -> str:
    if method not in PAYMENT_METHODS:
        raise ValueError("طريقة الدفع غير صالحة.")
    return method


def parse_business_date(
    value: str | date | None,
    label: str,
    *,
    allow_future: bool = False,
    today: date | None = None,
) -> date:
    """Parse and bound a business date.

    Event dates (contract signing, collection, purchase, expense) may be
    backdated for late recording but never future-dated and never absurdly
    old.  ``allow_future`` is only for scheduled dates such as a first due
    date, which callers bound separately.
    """
    if value is None:
        parsed = today or local_today()
    elif isinstance(value, datetime):
        parsed = value.date()
    elif isinstance(value, date):
        parsed = value
    else:
        try:
            parsed = date.fromisoformat(str(value).strip())
        except ValueError as exc:
            raise ValueError(f"{label} غير صالح.") from exc
    reference = today or local_today()
    if parsed < MIN_BUSINESS_DATE:
        raise ValueError(f"{label} قديم بشكل غير منطقي (قبل سنة 2000).")
    if not allow_future and parsed > reference:
        raise ValueError(f"{label} لا يمكن أن يكون في المستقبل.")
    return parsed


def parse_business_datetime(
    value: str | datetime | None,
    label: str,
    *,
    today: date | None = None,
) -> str:
    """Parse a business timestamp and return the stored local string."""
    if value is None:
        return local_now_str()
    if isinstance(value, datetime):
        parsed = value
        if parsed.tzinfo is not None:
            parsed = parsed.astimezone(ALGIERS_TZ).replace(tzinfo=None)
    else:
        text = str(value).strip()
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError as exc:
            raise ValueError(f"{label} غير صالح.") from exc
        if parsed.tzinfo is not None:
            parsed = parsed.astimezone(ALGIERS_TZ).replace(tzinfo=None)
        elif "T" not in text and " " not in text:
            parsed = datetime.combine(parsed.date(), time.min)
    parse_business_date(parsed.date(), label, today=today)
    return parsed.strftime("%Y-%m-%d %H:%M:%S")
