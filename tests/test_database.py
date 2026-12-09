"""Necesita PostgreSQL (`docker compose up -d --wait`). Usa una base temporal propia."""

import json
import sqlite3
import threading
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import make_conninfo

from harness.config.settings import DATABASE_URL
from harness.memory.database import Database
from harness.memory.manager import MemoryManager
from harness.memory.migrate_sqlite import migrate
from harness.observability.store import FlowEventStore


@pytest.fixture
def db():
    name = f"factorie_test_{uuid4().hex[:8]}"
    try:
        admin = psycopg.connect(DATABASE_URL, autocommit=True, connect_timeout=3)
    except psycopg.OperationalError:
        pytest.skip("PostgreSQL no está disponible")
    admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    database = Database(make_conninfo(DATABASE_URL, dbname=name))
    yield database
    database.close()
    admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))
    admin.close()


def _event(store, execution_id="e1", **fields):
    defaults = {"agent_id": "a", "agent_name": "agente", "kind": "tool_end"}
    return store.add(execution_id, **{**defaults, **fields})


def test_conversation_survives_restart(db):
    execution = MemoryManager(db).start_conversation("cli", "demo", "/x/demo")
    execution.mode = "team"
    MemoryManager(db).save_execution(execution)

    other = Database(db.url)  # como otro proceso
    memory = MemoryManager(other)
    assert memory.get_conversation("cli").mode == "team"
    listed = memory.list_executions()
    assert listed[0]["conversation_key"] == "cli" and json.dumps(listed)
    memory.reset_conversation("cli")
    assert memory.get_conversation("cli") is None
    other.close()


def test_events_and_summaries(db):
    store = FlowEventStore(db)
    _event(store, kind="run_start", data={"prompt": "WORKDIR: /x\n\nTAREA:\nhaz algo"})
    _event(store, status="error", parent_agent_id="a", agent_id="b")
    last = _event(store, kind="run_end", status="ok")
    assert store.last_id() == last
    assert [e["kind"] for e in store.for_execution("e1")] == ["run_start", "tool_end", "run_end"]
    summary = store.summaries()["e1"]
    assert (summary["title"], summary["state"], summary["errors"], summary["subagents"]) == ("haz algo", "done", 1, 1)
    assert json.dumps(store.since(0)) and json.dumps(summary)


def test_event_with_values_postgres_rejects(db):
    store = FlowEventStore(db)
    _event(store, title="a\x00b", data={"out": "x\x00\ud800", "n": float("nan"), "z": 1, "a": 2})
    event = store.since(0)[0]
    assert event["title"] == "ab"
    assert event["data"] == {"out": "x?", "n": "nan", "z": 1, "a": 2}
    assert list(event["data"]) == ["out", "n", "z", "a"]


def test_concurrent_writers_never_hide_events_from_the_poller(db):
    store = FlowEventStore(db)
    threads = [threading.Thread(target=lambda: [_event(store) for _ in range(40)]) for _ in range(6)]
    for thread in threads:
        thread.start()
    seen, after = [], 0
    while len(seen) < 240:
        alive = any(t.is_alive() for t in threads)
        batch = store.since(after)
        seen += [e["id"] for e in batch]
        after = seen[-1] if seen else 0
        if not alive and not batch:
            break
    assert len(seen) == 240


def test_migration_is_repeatable(db, tmp_path):
    source = tmp_path / "old.db"
    old = sqlite3.connect(source)
    old.executescript("""
        CREATE TABLE executions (execution_id TEXT, project_name TEXT, status TEXT, data TEXT, updated_at TEXT);
        CREATE TABLE conversations (conversation_key TEXT, execution_id TEXT, updated_at TEXT);
        CREATE TABLE flow_events (id INTEGER PRIMARY KEY, execution_id TEXT, ts REAL, agent_id TEXT,
            parent_agent_id TEXT, agent_name TEXT, kind TEXT, status TEXT, title TEXT, ref TEXT, data TEXT);
    """)
    now = "2026-01-01T00:00:00+00:00"
    data = json.dumps({"execution_id": "old", "project_name": "p", "workdir": "/p", "current_phase": "x"})
    old.execute("INSERT INTO executions VALUES ('old', 'p', 'running', ?, ?)", (data, now))
    old.execute("INSERT INTO conversations VALUES ('cli', 'old', ?)", (now,))
    insert = "INSERT INTO flow_events VALUES (?, 'old', ?, 'a', NULL, 'n', 'k', 'info', 't', NULL, '{}')"
    old.execute(insert, (1, 1.5))
    old.commit()

    _event(FlowEventStore(db), "new")  # ocupa el id 1 en PostgreSQL
    assert migrate(source, db) == {"executions": 1, "conversations": 1, "flow_events": 1}
    assert migrate(source, db) == {"executions": 0, "conversations": 0, "flow_events": 0}
    old.execute(insert, (2, 2.5))
    old.commit()
    old.close()
    assert migrate(source, db)["flow_events"] == 1
    assert [e["ts"] for e in FlowEventStore(db).for_execution("old")] == [1.5, 2.5]
    assert MemoryManager(db).get_conversation("cli").execution_id == "old"


def test_unreachable_database_explains_what_to_do():
    with pytest.raises(RuntimeError, match="docker compose up") as error:
        MemoryManager(Database("postgresql://u:secreto@127.0.0.1:1/x")).list_executions()
    assert "secreto" not in str(error.value)


def test_verification_decides_the_final_state(db):
    from harness.observability.tracer import FlowTracer

    store = FlowEventStore(db)
    tracer = FlowTracer("e1", store)
    _event(store, kind="run_start", status="running")
    _event(store, kind="run_end", status="ok", data={"response": "Listo"})
    tracer.record_verification("running", "Verificando", {})
    assert store.summaries()["e1"]["state"] == "running"
    checks = [{"name": "Arrancar", "status": "fail", "detail": "x", "command": ""}]
    tracer.record_verification("error", "NO terminado", {"checks": checks, "response": "## ❌", "fingerprint": "f"})
    assert store.summaries()["e1"]["state"] == "error"
    assert tracer.last_verification()["data"]["checks"] == checks
    tracer.record_verification("ok", "Verificado", {"checks": [], "response": "Listo. ¿Sigo?", "fingerprint": "g"})
    summary = store.summaries()["e1"]
    assert (summary["state"], summary["response"]) == ("done", "Listo. ¿Sigo?")
