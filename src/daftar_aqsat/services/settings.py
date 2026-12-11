"""Persistent shop preferences stored in the local SQLite database.

Reading shop identity is harmless (receipts need it); writing any
setting — shop data, the Tesseract executable path, idle-lock minutes —
is owner-only and audited by key name (values are not secrets, but the
audit trail stays minimal).
"""
from pathlib import Path

from daftar_aqsat.core.permissions import Actor, require
from daftar_aqsat.database.connection import connect
from daftar_aqsat.services.audit import record_audit

DEFAULT_IDLE_LOCK_MINUTES = 15


class SettingsService:
    def __init__(self, database_path, actor: Actor | None = None):
        self.database_path = Path(database_path)
        self.actor = actor

    def get(self, key, default=""):
        with connect(self.database_path) as db:
            row = db.execute(
                "SELECT setting_value FROM app_settings WHERE setting_key=?",
                (key,)).fetchone()
        return row["setting_value"] if row else default

    def all(self):
        with connect(self.database_path) as db:
            return {x["setting_key"]: x["setting_value"] for x in db.execute(
                "SELECT setting_key,setting_value FROM app_settings")}

    def idle_lock_minutes(self) -> int:
        try:
            value = int(self.get("idle_lock_minutes",
                                 str(DEFAULT_IDLE_LOCK_MINUTES)))
        except (TypeError, ValueError):
            return DEFAULT_IDLE_LOCK_MINUTES
        return max(0, min(value, 24 * 60))

    def set_many(self, values: dict):
        require(self.actor, "settings.manage")
        cleaned = {}
        for key, value in values.items():
            key = str(key)
            if key == "idle_lock_minutes":
                try:
                    minutes = int(value)
                except (TypeError, ValueError) as exc:
                    raise ValueError(
                        "مدة القفل التلقائي يجب أن تكون عدد دقائق صحيحًا."
                    ) from exc
                if minutes < 0 or minutes > 24 * 60:
                    raise ValueError(
                        "مدة القفل التلقائي بين 0 (تعطيل) و1440 دقيقة.")
                value = str(minutes)
            cleaned[key] = str(value)
        with connect(self.database_path) as db:
            before = {x["setting_key"]: x["setting_value"] for x in db.execute(
                "SELECT setting_key,setting_value FROM app_settings "
                "WHERE setting_key IN (%s)" % ",".join("?" * len(cleaned)),
                tuple(cleaned))} if cleaned else {}
            for key, value in cleaned.items():
                db.execute(
                    "INSERT INTO app_settings(setting_key,setting_value) "
                    "VALUES(?,?) ON CONFLICT(setting_key) DO UPDATE SET "
                    "setting_value=excluded.setting_value", (key, value))
            if cleaned:
                record_audit(
                    db, self.actor, "settings_changed", "app_settings", None,
                    "تغيير إعدادات: " + "، ".join(sorted(cleaned)),
                    before="؛ ".join(f"{k}={before.get(k, '')}"
                                      for k in sorted(cleaned)),
                    after="؛ ".join(f"{k}={cleaned[k]}"
                                     for k in sorted(cleaned)))
            db.commit()
