"""SQLite-backed idempotency key store with payload conflict detection."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from typing import Any

from enterprise_mcp_hub.schemas import WriteActionResult, utc_now


class IdempotencyKeyError(ValueError):
    """Raised when a guarded write is missing a valid idempotency key."""


class IdempotencyConflictError(RuntimeError):
    """Raised when an idempotency key is reused with a different tool or payload."""


def compute_payload_hash(tool_name: str, payload: dict[str, Any]) -> str:
    """Compute a deterministic SHA-256 fingerprint for a write tool invocation."""
    canonical = json.dumps(
        {"tool_name": tool_name, "payload": payload},
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class IdempotencyStore:
    """Thread-safe SQLite store guaranteeing at-most-once guarded write execution."""

    def __init__(self, db_path: str = ":memory:") -> None:
        self._db_path = db_path
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS idempotency_records (
                idempotency_key TEXT PRIMARY KEY,
                tool_name TEXT NOT NULL,
                payload_hash TEXT NOT NULL,
                result_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        self._conn.commit()

    @staticmethod
    def validate_key(idempotency_key: str) -> str:
        """Validate idempotency key format and return normalized string."""
        cleaned = idempotency_key.strip()
        if len(cleaned) < 4 or any(ch.isspace() for ch in cleaned):
            raise IdempotencyKeyError(
                "idempotency_key must be at least 4 non-whitespace characters."
            )
        return cleaned

    def lookup(
        self,
        *,
        idempotency_key: str,
        tool_name: str,
        payload_hash: str,
    ) -> WriteActionResult | None:
        """Return a replayed WriteActionResult or raise on payload mismatch."""
        with self._lock:
            row = self._conn.execute(
                """
                SELECT tool_name, payload_hash, result_json
                FROM idempotency_records
                WHERE idempotency_key = ?
                """,
                (idempotency_key,),
            ).fetchone()

        if row is None:
            return None

        existing_tool, existing_hash, result_json = row
        if existing_tool != tool_name or existing_hash != payload_hash:
            raise IdempotencyConflictError(
                f"Idempotency key {idempotency_key!r} was already used for "
                f"tool={existing_tool!r} with a different payload."
            )

        stored = WriteActionResult.model_validate_json(result_json)
        return stored.model_copy(
            update={
                "status": "replayed",
                "replayed": True,
                "message": f"Replayed idempotent result for key {idempotency_key!r}.",
            }
        )

    def save(self, result: WriteActionResult) -> None:
        """Persist an executed WriteActionResult under its idempotency key."""
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO idempotency_records (
                    idempotency_key,
                    tool_name,
                    payload_hash,
                    result_json,
                    created_at
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (
                    result.idempotency_key,
                    result.tool_name,
                    result.payload_hash,
                    result.model_dump_json(),
                    utc_now().isoformat(),
                ),
            )
            self._conn.commit()

    def count(self) -> int:
        """Return total persisted idempotency entries."""
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) FROM idempotency_records").fetchone()
        return int(row[0]) if row else 0

    def close(self) -> None:
        """Close the underlying SQLite connection."""
        with self._lock:
            self._conn.close()
