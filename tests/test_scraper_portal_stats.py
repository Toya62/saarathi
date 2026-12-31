"""Tests for migration 019_scraper_run_portal_stats and per-portal breakdown."""

import json

from src.db.database import (
    create_scraper_run,
    get_user_scraper_runs,
    setup_db,
    update_scraper_run,
)


def _create_user(conn, email: str = "stats@example.com") -> int:
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO users (email, hashed_password, role, tier) VALUES (?, ?, ?, ?)",
        (email, "hash", "candidate", "pro"),
    )
    conn.commit()
    return cur.lastrowid


def test_migration_019_adds_portal_stats_column(tmp_path):
    db_file = tmp_path / "stats_mig.db"
    conn = setup_db(db_file)
    try:
        cur = conn.cursor()
        cur.execute("PRAGMA table_info(scraper_runs)")
        cols = {row[1] for row in cur.fetchall()}
        assert "portal_stats_json" in cols

        cur.execute(
            "SELECT version FROM schema_migrations WHERE version = ?",
            ("019_scraper_run_portal_stats",),
        )
        assert cur.fetchone() is not None
    finally:
        conn.close()


def test_update_and_get_portal_stats_list(tmp_path):
    db_file = tmp_path / "stats_list.db"
    conn = setup_db(db_file)
    try:
        uid = _create_user(conn)
        run_id = create_scraper_run(uid, portal="all", days=1, queries="Engineer", conn=conn)

        payload = [
            {"portal": "LinkedIn", "found": 14, "new": 6, "skipped": 8},
            {"portal": "Indeed", "found": 9, "new": 3, "skipped": 6},
        ]
        update_scraper_run(
            run_id,
            status="completed",
            jobs_scraped=23,
            jobs_matched=9,
            portal_stats=payload,
            conn=conn,
        )

        runs = get_user_scraper_runs(uid, conn=conn)
        assert len(runs) == 1
        assert runs[0]["portal_stats"] == payload
    finally:
        conn.close()


def test_update_and_get_portal_stats_dict(tmp_path):
    db_file = tmp_path / "stats_dict.db"
    conn = setup_db(db_file)
    try:
        uid = _create_user(conn)
        run_id = create_scraper_run(uid, portal="all", days=1, queries="Architect", conn=conn)

        update_scraper_run(
            run_id,
            status="completed",
            jobs_scraped=10,
            jobs_matched=4,
            portal_stats={"linkedin": {"found": 10, "new": 4, "skipped": 6}},
            conn=conn,
        )

        runs = get_user_scraper_runs(uid, conn=conn)
        assert len(runs) == 1
        assert runs[0]["portal_stats"] == [
            {"portal": "linkedin", "found": 10, "new": 4, "skipped": 6}
        ]
    finally:
        conn.close()


def test_update_without_portal_stats_preserves_existing(tmp_path):
    db_file = tmp_path / "stats_preserve.db"
    conn = setup_db(db_file)
    try:
        uid = _create_user(conn)
        run_id = create_scraper_run(uid, portal="linkedin", days=1, queries="Dev", conn=conn)

        initial = [{"portal": "LinkedIn", "found": 5, "new": 2, "skipped": 3}]
        update_scraper_run(
            run_id,
            status="running",
            jobs_scraped=5,
            portal_stats=initial,
            conn=conn,
        )
        # Second update omits portal_stats; existing value must remain intact.
        update_scraper_run(
            run_id,
            status="completed",
            jobs_scraped=5,
            jobs_matched=2,
            conn=conn,
        )

        runs = get_user_scraper_runs(uid, conn=conn)
        assert runs[0]["portal_stats"] == initial
    finally:
        conn.close()


def test_null_and_malformed_portal_stats_return_empty_list(tmp_path):
    db_file = tmp_path / "stats_bad.db"
    conn = setup_db(db_file)
    try:
        uid = _create_user(conn)
        run_null = create_scraper_run(uid, portal="linkedin", days=1, queries="A", conn=conn)
        run_bad = create_scraper_run(uid, portal="indeed", days=1, queries="B", conn=conn)

        cur = conn.cursor()
        cur.execute(
            "UPDATE scraper_runs SET portal_stats_json = ? WHERE id = ?",
            ("{not valid json", run_bad),
        )
        conn.commit()

        runs = {r["id"]: r for r in get_user_scraper_runs(uid, conn=conn)}
        assert runs[run_null]["portal_stats"] == []
        assert runs[run_bad]["portal_stats"] == []
    finally:
        conn.close()
