"""Mirror the case into schema dme on the Handover Supabase project. Public tables are left alone."""

from __future__ import annotations

import os

import psycopg
from psycopg.types.json import Json

DDL = """
create schema if not exists dme;
create table if not exists dme.case (
    case_id text primary key,
    scenario text not null,
    phase text,
    status text,
    snapshot jsonb not null,
    updated_at timestamptz not null default now()
);
create table if not exists dme.event_log (
    case_id text not null,
    seq integer not null,
    event jsonb not null,
    primary key (case_id, seq)
);
create table if not exists dme.supplier_attempt (
    id bigint generated always as identity primary key,
    case_id text not null,
    supplier text not null,
    payload jsonb not null,
    created_at timestamptz not null default now()
);
"""


def enabled() -> bool:
    return bool(os.environ.get("PGHOST") and os.environ.get("PGPASSWORD"))


def connect():
    return psycopg.connect(
        host=os.environ["PGHOST"],
        port=int(os.environ.get("PGPORT") or 5432),
        user=os.environ.get("PGUSER") or "postgres",
        password=os.environ["PGPASSWORD"],
        dbname=os.environ.get("PGDATABASE") or "postgres",
        sslmode="require",
        connect_timeout=8,
    )


def ensure_schema() -> None:
    if not enabled():
        return
    with connect() as conn:
        conn.execute(DDL)
        conn.commit()


def save_case(case_id: str, scenario: str, phase: str, status: str, snapshot: dict) -> None:
    if not enabled():
        return
    with connect() as conn:
        conn.execute(
            """
            insert into dme.case (case_id, scenario, phase, status, snapshot, updated_at)
            values (%s, %s, %s, %s, %s, now())
            on conflict (case_id) do update
            set phase = excluded.phase,
                status = excluded.status,
                snapshot = excluded.snapshot,
                updated_at = now()
            """,
            (case_id, scenario, phase, status, Json(snapshot)),
        )
        conn.commit()


def save_event(case_id: str, seq: int, event: dict) -> None:
    if not enabled():
        return
    with connect() as conn:
        conn.execute(
            """
            insert into dme.event_log (case_id, seq, event)
            values (%s, %s, %s)
            on conflict (case_id, seq) do nothing
            """,
            (case_id, seq, Json(event)),
        )
        conn.commit()


def save_attempt(case_id: str, supplier: str, payload: dict) -> None:
    if not enabled():
        return
    with connect() as conn:
        conn.execute(
            "insert into dme.supplier_attempt (case_id, supplier, payload) values (%s, %s, %s)",
            (case_id, supplier, Json(payload)),
        )
        conn.commit()


def ping() -> str:
    if not enabled():
        return "skipped"
    with connect() as conn:
        row = conn.execute("select current_schema(), current_database()").fetchone()
    return f"{row[1]}"
