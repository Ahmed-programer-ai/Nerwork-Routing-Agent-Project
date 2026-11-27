import json
import sqlite3
from pathlib import Path
from typing import Any

DB_PATH = Path(__file__).resolve().parent.parent / "network_routing.db"


def connect() -> sqlite3.Connection:
    connection = sqlite3.connect(DB_PATH)
    connection.row_factory = sqlite3.Row
    return connection


def initialize() -> None:
    with connect() as db:
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                scenario TEXT NOT NULL,
                config TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS results (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id INTEGER NOT NULL,
                metrics TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(session_id) REFERENCES sessions(id)
            );
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id INTEGER,
                event_type TEXT NOT NULL,
                message TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            """
        )


def create_session(name: str, scenario: str, config: dict[str, Any]) -> int:
    with connect() as db:
        cursor = db.execute(
            "INSERT INTO sessions(name, scenario, config) VALUES (?, ?, ?)",
            (name, scenario, json.dumps(config)),
        )
        return int(cursor.lastrowid)


def save_result(session_id: int, metrics: dict[str, Any]) -> int:
    with connect() as db:
        cursor = db.execute(
            "INSERT INTO results(session_id, metrics) VALUES (?, ?)",
            (session_id, json.dumps(metrics)),
        )
        return int(cursor.lastrowid)


def get_experiments() -> list[dict[str, Any]]:
    with connect() as db:
        rows = db.execute(
            """
            SELECT s.id, s.name, s.scenario, s.config, s.created_at,
                   r.id AS result_id, r.metrics
            FROM sessions s
            LEFT JOIN results r ON r.session_id = s.id
            ORDER BY s.created_at DESC
            """
        ).fetchall()
    return [
        {
            "id": row["id"],
            "name": row["name"],
            "scenario": row["scenario"],
            "config": json.loads(row["config"]),
            "created_at": row["created_at"],
            "metrics": json.loads(row["metrics"]) if row["metrics"] else None,
        }
        for row in rows
    ]
