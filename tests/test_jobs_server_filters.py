"""Tests for Phase 2 server-side jobs filtering, slim payload, detail endpoint, and ETag/304."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from src.dashboard.app import app
from src.dashboard.cache import clear_all_caches
from src.dashboard.routers import jobs as jobs_router
from src.dashboard.routers.auth import create_access_token
from src.db.database import create_user, get_db_connection, setup_db


@pytest.fixture
def client():
    setup_db().close()
    jobs_router._reset_jobs_perf_caches()
    clear_all_caches()
    return TestClient(app)


def _make_user(role: str = "admin"):
    email = f"phase2_{role}_{uuid.uuid4().hex[:8]}@example.com"
    user = create_user(email, "password123", f"Phase2 {role}", role=role, tier="pro", is_verified=True)
    token = create_access_token({
        "sub": f"user_{user['id']}",
        "user_id": user["id"],
        "id": user["id"],
        "email": email,
        "role": role,
    })
    return {"Authorization": f"Bearer {token}"}, user


def _seed_jobs(user_id: int):
    tag = uuid.uuid4().hex[:6]
    today_str = datetime.utcnow().strftime("%Y-%m-%d 12:00:00")
    old_str = (datetime.utcnow() - timedelta(days=45)).strftime("%Y-%m-%d 12:00:00")
    rows = [
        (
            f"Alpha GmbH {tag}",
            f"Senior Python Engineer {tag}",
            f"https://example.com/p2/{tag}/1",
            "Berlin, Germany",
            "Build distributed Python APIs and Kubernetes services.",
            "linkedin",
            today_str,
            today_str[:10],
            92,
            "Python, Kubernetes",
            "Go",
            "Strong backend match",
        ),
        (
            f"Zeta Labs {tag}",
            f"Data Analyst {tag}",
            f"https://example.com/p2/{tag}/2",
            "Munich, Germany",
            "SQL dashboards and BI reporting.",
            "indeed",
            old_str,
            old_str[:10],
            75,
            "SQL, Tableau",
            "Python",
            "Solid analytics match",
        ),
        (
            f"Middle AG {tag}",
            f"Backend Developer {tag}",
            f"https://example.com/p2/{tag}/3",
            "Hamburg, Germany",
            "FastAPI microservices on PostgreSQL.",
            "xing",
            today_str,
            today_str[:10],
            84,
            "FastAPI, PostgreSQL",
            "Docker",
            "Good API match",
        ),
    ]
    job_ids: list[int] = []
    with get_db_connection() as conn:
        cur = conn.cursor()
        for (
            company, title, url, location, desc, portal,
            scraped_at, date_posted, score, matched, gaps, summary,
        ) in rows:
            cur.execute(
                """INSERT INTO jobs
                   (company, title, url, location, description, portal, scraped_by_user_id, scraped_at, date_posted)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (company, title, url, location, desc, portal, user_id, scraped_at, date_posted),
            )
            jid = int(cur.lastrowid)
            job_ids.append(jid)
            cur.execute(
                """INSERT INTO user_jobs
                   (user_id, job_id, status, score, matched_skills, gaps, summary)
                   VALUES (?, ?, 'APPROVED', ?, ?, ?, ?)""",
                (user_id, jid, score, matched, gaps, summary),
            )
        conn.commit()
    return tag, job_ids


def test_server_filter_q_and_location(client):
    headers, user = _make_user()
    tag, _ = _seed_jobs(user["id"])

    res_q = client.get(f"/api/jobs?file=ai_approved&q=Python+Engineer+{tag}&limit=20&offset=0", headers=headers)
    assert res_q.status_code == 200
    data_q = res_q.json()
    assert data_q["total"] == 1
    assert f"Alpha GmbH {tag}" in data_q["items"][0]["company"]

    res_loc = client.get(f"/api/jobs?file=ai_approved&q={tag}&location=Munich&limit=20&offset=0", headers=headers)
    assert res_loc.status_code == 200
    data_loc = res_loc.json()
    assert data_loc["total"] == 1
    assert f"Zeta Labs {tag}" in data_loc["items"][0]["company"]


def test_server_filter_q_parameterized_no_sql_injection(client):
    headers, user = _make_user()
    tag, _ = _seed_jobs(user["id"])

    evil = "' OR 1=1 --"
    res = client.get("/api/jobs", params={"file": "ai_approved", "q": evil, "limit": 20, "offset": 0}, headers=headers)
    assert res.status_code == 200
    assert res.json()["total"] == 0

    res_sort = client.get(
        "/api/jobs",
        params={"file": "ai_approved", "q": tag, "sort": "company; DROP TABLE jobs;--", "limit": 20, "offset": 0},
        headers=headers,
    )
    assert res_sort.status_code == 200
    assert res_sort.json()["total"] == 3


def test_server_filter_date_window(client):
    headers, user = _make_user()
    tag, _ = _seed_jobs(user["id"])

    res_7d = client.get(
        f"/api/jobs?file=ai_approved&q={tag}&date=7d&limit=20&offset=0",
        headers=headers,
    )
    assert res_7d.status_code == 200
    assert res_7d.json()["total"] == 2
    companies = [item["company"] for item in res_7d.json()["items"]]
    assert f"Alpha GmbH {tag}" in companies
    assert f"Middle AG {tag}" in companies
    assert f"Zeta Labs {tag}" not in companies


def test_server_sort_allowlist(client):
    headers, user = _make_user()
    tag, _ = _seed_jobs(user["id"])

    res_comp = client.get(
        f"/api/jobs?file=ai_approved&q={tag}&sort=company_asc&limit=20&offset=0",
        headers=headers,
    )
    assert res_comp.status_code == 200
    comp_order = [item["company"] for item in res_comp.json()["items"]]
    assert comp_order == [
        f"Alpha GmbH {tag}",
        f"Middle AG {tag}",
        f"Zeta Labs {tag}",
    ]

    res_title = client.get(
        f"/api/jobs?file=ai_approved&q={tag}&sort=title_asc&limit=20&offset=0",
        headers=headers,
    )
    assert res_title.status_code == 200
    title_order = [item["title"] for item in res_title.json()["items"]]
    assert title_order == [
        f"Backend Developer {tag}",
        f"Data Analyst {tag}",
        f"Senior Python Engineer {tag}",
    ]

    res_score = client.get(
        f"/api/jobs?file=ai_approved&q={tag}&sort=score_desc&limit=20&offset=0",
        headers=headers,
    )
    assert res_score.status_code == 200
    scores = [item["score"] for item in res_score.json()["items"]]
    assert scores == [92, 84, 75]


def test_slim_list_payload_omits_heavy_fields(client):
    headers, user = _make_user()
    tag, _ = _seed_jobs(user["id"])

    res_full = client.get(
        f"/api/jobs?file=ai_approved&q={tag}&limit=10&offset=0",
        headers=headers,
    )
    assert res_full.status_code == 200
    full_item = res_full.json()["items"][0]
    assert "matched_skills" in full_item
    assert "gemini_summary" in full_item
    assert "gemini_gaps" in full_item

    res_slim = client.get(
        f"/api/jobs?file=ai_approved&q={tag}&limit=10&offset=0&slim=true",
        headers=headers,
    )
    assert res_slim.status_code == 200
    slim_item = res_slim.json()["items"][0]
    for omitted in ("summary", "matched_skills", "gaps", "gemini_summary", "gemini_matched_skills", "gemini_gaps", "description"):
        assert omitted not in slim_item
    assert slim_item["company"] == full_item["company"]
    assert slim_item["title"] == full_item["title"]


def test_job_detail_endpoint_scoped_to_current_user(client):
    headers_a, user_a = _make_user(role="candidate")
    headers_b, _user_b = _make_user(role="candidate")
    _, job_ids = _seed_jobs(user_a["id"])
    target_id = job_ids[0]

    res_a = client.get(f"/api/jobs/{target_id}/detail", headers=headers_a)
    assert res_a.status_code == 200
    detail_a = res_a.json()
    assert detail_a["id"] == target_id
    assert detail_a["summary"] == "Strong backend match"
    assert detail_a["matched_skills"] == "Python, Kubernetes"
    assert detail_a["gaps"] == "Go"
    assert "distributed Python APIs" in detail_a["description"]

    # Another user must not see user_a's private evaluation fields
    res_b = client.get(f"/api/jobs/{target_id}/detail", headers=headers_b)
    assert res_b.status_code == 200
    detail_b = res_b.json()
    assert detail_b["id"] == target_id
    assert detail_b["summary"] == ""
    assert detail_b["matched_skills"] == ""
    assert detail_b["gaps"] == ""

    res_404 = client.get("/api/jobs/99999999/detail", headers=headers_a)
    assert res_404.status_code == 404


def test_jobs_list_etag_and_304_not_modified(client):
    headers, user = _make_user()
    tag, _ = _seed_jobs(user["id"])

    url = f"/api/jobs?file=ai_approved&q={tag}&limit=10&offset=0"
    res1 = client.get(url, headers=headers)
    assert res1.status_code == 200
    etag = res1.headers.get("etag")
    cache_control = res1.headers.get("cache-control")
    assert etag and etag.startswith('W/"')
    assert cache_control == "private, max-age=30, stale-while-revalidate=120"

    res2 = client.get(url, headers={**headers, "If-None-Match": etag})
    assert res2.status_code == 304
    assert res2.headers.get("etag") == etag
    assert res2.headers.get("cache-control") == "private, max-age=30, stale-while-revalidate=120"
