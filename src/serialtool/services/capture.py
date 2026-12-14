"""Lossless per-chunk capture. SerialService serializes all calls under its recording lock."""

import json
import sqlite3
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from serialtool.core.models import SerialConfig


class RawCapture:
    def __init__(self, directory: Path, config: SerialConfig):
        directory.mkdir(parents=True, exist_ok=True)
        self.path = directory / f"capture_{datetime.now():%Y%m%d_%H%M%S}_{uuid4().hex}.sqlite3"
        db = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        try:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=NORMAL")
            db.execute("PRAGMA user_version=1")
            db.execute("CREATE TABLE session (config_json TEXT NOT NULL)")
            db.execute("INSERT INTO session VALUES (?)", (json.dumps(config.metadata()),))
            db.execute(
                "CREATE TABLE chunks (id INTEGER PRIMARY KEY, recorded_at TEXT NOT NULL, "
                "direction TEXT NOT NULL CHECK(direction IN ('RX','TX')), payload BLOB NOT NULL)"
            )
        except sqlite3.Error:
            db.close()
            raise
        self.db = db

    def write(self, direction: str, data: bytes, stamp: str) -> None:
        self.db.execute(
            "INSERT INTO chunks (recorded_at,direction,payload) VALUES (?,?,?)",
            (stamp, direction, data),
        )

    def close(self) -> None:
        try:
            self.db.execute("PRAGMA wal_checkpoint(PASSIVE)")
        finally:
            self.db.close()
