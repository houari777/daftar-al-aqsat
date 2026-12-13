"""Explicit audit events with before/after summaries.

Automatic SQLite triggers already record generic insert/update/delete
events.  This helper records the sensitive business events triggers
cannot describe: exports, backup/restore, failed logins, settings
changes, password changes, logout/lock and financial reversals.
Passwords and document contents are never passed here.
"""
from __future__ import annotations

import sqlite3

from daftar_aqsat.core.local_time import local_now_str
from daftar_aqsat.core.permissions import Actor


def record_audit(db: sqlite3.Connection, actor: Actor | None, action: str,
                 entity_type: str, entity_id: int | None = None,
                 details: str = "", before: str | None = None,
                 after: str | None = None) -> None:
    columns = {row[1] for row in db.execute("PRAGMA table_info(audit_log)")}
    user_id = actor.id if actor else None
    if {"before_value", "after_value"} <= columns:
        db.execute(
            """INSERT INTO audit_log
               (user_id, action, entity_type, entity_id, details,
                before_value, after_value, created_at)
               VALUES (?,?,?,?,?,?,?,?)""",
            (user_id, action, entity_type, entity_id, details,
             before, after, local_now_str()))
    else:  # pre-v3 database not yet migrated
        db.execute(
            """INSERT INTO audit_log
               (user_id, action, entity_type, entity_id, details, created_at)
               VALUES (?,?,?,?,?,?)""",
            (user_id, action, entity_type, entity_id, details,
             local_now_str()))
