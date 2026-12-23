"""`test_screenshot_paths.py`'s other two paths (#251, #314): a heal's first
look, and a step that failed in a replay that also asks for the "before"
screenshots. That file holds the helpers and the test's body, and says what is
checked; the cases run here so CI's shards can take them apart from its own
(ADR-0029's #425 amendment)."""

from collections.abc import Iterator
from pathlib import Path

import pytest

from packages.runner.tests.document_fixtures import Sites, serving_sites
from packages.runner.tests.screenshot_pages import CASES
from packages.runner.tests.test_screenshot_paths import (
    Through,
    evidence_shows_no_bound_value,
)


@pytest.fixture
def sites(monkeypatch: pytest.MonkeyPatch) -> Iterator[Sites]:
    with serving_sites(monkeypatch) as served:
        yield served


@pytest.mark.parametrize("name", list(CASES))
@pytest.mark.parametrize("through", ["heal", "before"])
def test_no_saved_evidence_screenshot_shows_a_bound_value_whatever_the_page_does(
    sites: Sites,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    through: Through,
    name: str,
) -> None:
    evidence_shows_no_bound_value(sites, tmp_path, monkeypatch, through, name)
