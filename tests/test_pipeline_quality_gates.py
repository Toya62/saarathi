"""Regression tests for pipeline quality gates (BA truncation, LinkedIn date_posted,
hard-blocker filters, canonical URL lang stripping, and compiler verdict/URL lookup).
"""

from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

from src.core.dedup import canonical_job_url
from src.core.filters import (
    GERMAN_HARD_PATTERNS,
    HIGH_EXP_PATTERNS,
    NON_FULLTIME_TITLE_PAT,
)
from src.scrapers.ba import scrape_arbeitsagentur
from src.scrapers.linkedin import _parse_relative_posted_time


def test_canonical_job_url_strips_lang_param():
    u1 = canonical_job_url("https://www.arbeitsagentur.de/jobsuche/jobdetail/MTM2NDQtMzE2NDMzLVMgMQ?lang=en")
    u2 = canonical_job_url("https://www.arbeitsagentur.de/jobsuche/jobdetail/MTM2NDQtMzE2NDMzLVMgMQ")
    assert u1 == u2


def test_linkedin_relative_posted_time_en_and_de():
    now = datetime(2026, 12, 26, 12, 0, tzinfo=timezone.utc)
    d_en, h_en = _parse_relative_posted_time("2 days ago", now=now)
    assert d_en == "2026-12-24"
    assert h_en == 48.0

    d_de, h_de = _parse_relative_posted_time("vor 3 Stunden", now=now)
    assert d_de == "2026-12-26"
    assert h_de == 3.0

    d_just, h_just = _parse_relative_posted_time("Just now", now=now)
    assert d_just == "2026-12-26"
    assert h_just == 0.5


def test_filters_catch_open_apps_promotion_5yr_and_deutsch_auf_c1():
    import re

    assert NON_FULLTIME_TITLE_PAT.search("Unsolicited Application")
    assert NON_FULLTIME_TITLE_PAT.search("Initiative Application")
    assert NON_FULLTIME_TITLE_PAT.search("Open Application – Hades Mining (m/w/d)")
    assert NON_FULLTIME_TITLE_PAT.search("Mathematiker - Promotion (m/w/d)")

    assert any(
        re.search(pat, "We require 5 years of experience in cloud engineering", re.I)
        for pat in HIGH_EXP_PATTERNS
    )

    assert any(
        re.search(pat, "Du bringst Deutsch auf C1 und Englisch B2 mit.", re.I)
        for pat in GERMAN_HARD_PATTERNS
    )


def test_ba_fetches_external_url_when_detail_is_short_but_over_200():
    short_detail = "A" * 950
    long_ext = "Full external description " * 80

    search_resp = MagicMock(ok=True)
    search_resp.json.return_value = {
        "ergebnisliste": [
            {
                "referenznummer": "13644-316433-S",
                "stellenangebotsTitel": "Python Engineer",
                "firma": {"name": "Example GmbH"},
                "aktuelleVeroeffentlichungsdatum": datetime.now(tz=timezone.utc).strftime("%Y-%m-%d"),
            }
        ]
    }
    detail_resp = MagicMock(ok=True)
    detail_resp.json.return_value = {
        "stellenangebotsBeschreibung": short_detail,
        "externeURL": "https://example.com/job/123",
    }

    with (
        patch("src.scrapers.ba._ba_get", side_effect=[search_resp, detail_resp]),
        patch("src.scrapers.ba._fetch_external_job_description", return_value=long_ext) as mock_ext,
    ):
        jobs = scrape_arbeitsagentur("Python", max_results=1)

    mock_ext.assert_called_once_with("https://example.com/job/123")
    assert len(jobs) == 1
    assert jobs[0]["description"] == long_ext
