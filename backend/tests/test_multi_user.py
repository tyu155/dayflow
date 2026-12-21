import os
import sys
import sqlite3
import tempfile
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

# Start from the pre-multi-user SQLite schema to exercise the real upgrade path.
database_path = Path(tempfile.gettempdir()) / f"dayflow-migration-{uuid.uuid4().hex}.db"
os.environ["DATABASE_URL"] = f"sqlite:///{database_path.as_posix()}"
os.environ["SECRET_KEY"] = "test-only-secret-key-that-is-long-enough"
os.environ["ADMIN_USERNAME"] = "legacy"
os.environ["ADMIN_PASSWORD"] = "legacy-password"
os.environ["CORS_ORIGINS"] = "http://testserver"

connection = sqlite3.connect(database_path)
connection.execute("""
CREATE TABLE tasks (
    id INTEGER NOT NULL PRIMARY KEY,
    parent_id INTEGER,
    title VARCHAR(240) NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    category VARCHAR(60) NOT NULL DEFAULT 'Другое',
    priority VARCHAR(20) NOT NULL DEFAULT 'normal',
    deadline DATETIME,
    status VARCHAR(20) NOT NULL DEFAULT 'planned',
    is_template BOOLEAN NOT NULL DEFAULT 0,
    important BOOLEAN NOT NULL DEFAULT 0,
    estimated_minutes INTEGER,
    created_at DATETIME NOT NULL,
    updated_at DATETIME NOT NULL
)
""")
connection.execute(
    """INSERT INTO tasks
       (id, parent_id, title, description, category, priority, deadline, status,
        is_template, important, estimated_minutes, created_at, updated_at)
       VALUES (1, NULL, 'Legacy task', '', 'Другое', 'normal', NULL, 'planned',
               0, 0, NULL, '2026-01-01T00:00:00', '2026-01-01T00:00:00')"""
)
connection.commit()
connection.close()

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient
from app.database import SessionLocal
from app.models import TimeEntry
from app.main import app

client = TestClient(app)


def login(username: str, password: str) -> dict:
    response = client.post("/api/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def register(username: str, email: str) -> dict:
    response = client.post(
        "/api/auth/register",
        json={"username": username, "email": email, "password": "secure-test-password"},
    )
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def test_legacy_data_is_preserved_and_users_are_isolated():
    legacy_headers = login("legacy", "legacy-password")
    legacy_tasks = client.get("/api/tasks", headers=legacy_headers)
    assert legacy_tasks.status_code == 200
    assert [task["title"] for task in legacy_tasks.json()] == ["Legacy task"]

    alice_headers = register("alice", "alice@example.test")
    bob_headers = register("bob", "bob@example.test")

    created = client.post(
        "/api/tasks",
        headers=alice_headers,
        json={"title": "Alice private task", "status": "planned"},
    )
    assert created.status_code == 200, created.text
    alice_task_id = created.json()["id"]

    assert [t["title"] for t in client.get("/api/tasks", headers=alice_headers).json()] == [
        "Alice private task"
    ]
    assert client.get("/api/tasks", headers=bob_headers).json() == []
    assert [t["title"] for t in client.get("/api/tasks", headers=legacy_headers).json()] == [
        "Legacy task"
    ]

    cross_user_patch = client.patch(
        f"/api/tasks/{alice_task_id}",
        headers=bob_headers,
        json={"title": "stolen"},
    )
    assert cross_user_patch.status_code == 404

    start = "2026-12-20T09:00:00+00:00"
    end = "2026-12-20T10:00:00+00:00"
    scheduled = client.post(
        f"/api/tasks/{alice_task_id}/schedule",
        headers=alice_headers,
        json={"task_id": alice_task_id, "starts_at": start, "ends_at": end},
    )
    assert scheduled.status_code == 200, scheduled.text

    bob_schedule = client.get(
        "/api/schedule",
        headers=bob_headers,
        params={"start": "2026-12-20T00:00:00+00:00", "end": "2026-12-21T00:00:00+00:00"},
    )
    assert bob_schedule.status_code == 200
    assert bob_schedule.json() == []

    assert client.get("/api/export", headers=bob_headers).json()["tasks"] == []


# SQLite statistics must include completed timer entries as well.
def test_stats_include_tracked_time_per_user():
    alice_headers = login("legacy", "legacy-password")
    task_response = client.post(
        "/api/tasks", headers=alice_headers,
        json={"title": "Tracked task", "status": "planned"},
    )
    assert task_response.status_code == 200, task_response.text
    task_id = task_response.json()["id"]
    started = datetime(2026, 12, 20, 9, 0, tzinfo=timezone.utc)
    with SessionLocal() as db:
        db.add(TimeEntry(task_id=task_id, started_at=started, ended_at=started + timedelta(minutes=45)))
        db.commit()
    response = client.get("/api/stats", headers=alice_headers)
    assert response.status_code == 200, response.text
    assert response.json()["tracked_seconds"] == 2700

    bob_headers = register("stats-bob", "stats-bob@example.test")
    bob_stats = client.get("/api/stats", headers=bob_headers)
    assert bob_stats.status_code == 200, bob_stats.text
    assert bob_stats.json()["tracked_seconds"] == 0
