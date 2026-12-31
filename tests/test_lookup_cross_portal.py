"""Regression tests for cross-portal lookup redirects (e.g. LinkedIn -> Personio)."""

from src.dashboard.routers.tracker import (
    _canonical_job_url,
    _extract_job_ids,
    _lookup_match_confidence,
    _score_lookup_candidate,
)


def test_cross_portal_linkedin_to_personio_redirect_matches_company_and_title():
    target_url = "https://rausgegangen.jobs.personio.de/job/2947641/apply?display=de"
    row_url = "https://www.linkedin.com/jobs/view/4503507005"
    canon = [_canonical_job_url(target_url)]
    target_ids = _extract_job_ids(target_url, "2947641")

    ok, score = _score_lookup_candidate(
        canon_candidates=canon,
        target_ids=target_ids,
        ats_slugs={"rausgegangen"},
        target_url_present=True,
        target_co_lower="rausgegangen",
        target_co_slug="rausgegangen",
        target_position="TRACKING & ANALYTICS ENGINEER (m/w/d)",
        row_url=row_url,
        row_company="Rausgegangen",
        row_position="TRACKING & ANALYTICS ENGINEER (m/w/d) Ei",
        has_file=True,
    )
    assert ok is True
    assert score > 1000

    conf, reason = _lookup_match_confidence(
        row_url=row_url,
        row_company="Rausgegangen",
        row_position="TRACKING & ANALYTICS ENGINEER (m/w/d) Ei",
        canon_candidates=canon,
        target_ids=target_ids,
        ats_slugs={"rausgegangen"},
        target_url_present=True,
        target_co_lower="rausgegangen",
        target_co_slug="rausgegangen",
        target_position="TRACKING & ANALYTICS ENGINEER (m/w/d)",
    )
    assert conf >= 0.85
    assert reason == "company_and_title"


def test_same_host_job_id_conflict_still_rejects():
    target_url = "https://rausgegangen.jobs.personio.de/job/2947641/apply"
    row_url = "https://rausgegangen.jobs.personio.de/job/9999999"
    ok, score = _score_lookup_candidate(
        canon_candidates=[_canonical_job_url(target_url)],
        target_ids=_extract_job_ids(target_url, "2947641"),
        ats_slugs={"rausgegangen"},
        target_url_present=True,
        target_co_lower="rausgegangen",
        target_co_slug="rausgegangen",
        target_position="TRACKING & ANALYTICS ENGINEER (m/w/d)",
        row_url=row_url,
        row_company="Rausgegangen",
        row_position="TRACKING & ANALYTICS ENGINEER (m/w/d)",
        has_file=True,
    )
    assert ok is False
    assert score == 0


def test_cross_portal_wrong_title_still_rejects():
    target_url = "https://rausgegangen.jobs.personio.de/job/2947641/apply"
    row_url = "https://www.linkedin.com/jobs/view/4503507005"
    ok, score = _score_lookup_candidate(
        canon_candidates=[_canonical_job_url(target_url)],
        target_ids=_extract_job_ids(target_url, "2947641"),
        ats_slugs={"rausgegangen"},
        target_url_present=True,
        target_co_lower="rausgegangen",
        target_co_slug="rausgegangen",
        target_position="Frontend Designer (m/w/d)",
        row_url=row_url,
        row_company="Rausgegangen",
        row_position="TRACKING & ANALYTICS ENGINEER (m/w/d) Ei",
        has_file=True,
    )
    assert ok is False
    assert score == 0
