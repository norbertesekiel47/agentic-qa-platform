"""No `subjects` row names an expectation that a model judges (#544, ADR-0015).

A row needs a check that names its target (`contract_problems` in aqa_core), and a
`model_verify` check isn't one, so no compiled script could ever meet such a row.

Run: uv run pytest bench/harness/test_subject_rows.py
"""

import shutil
import tempfile
import unittest
from pathlib import Path

from aqa_core.project import load_project

APPS = Path(__file__).resolve().parents[2] / "bench/apps"
# The row that #544 removed from Conduit's config, which `retag-article`'s two follow.
REMOVED = (
    "  - { spec: update-settings-model, expect: 4, "
    "region: div.user-info, part: div.user-picture }\n"
)
NEXT = "  - { spec: retag-article, expect: 1,"


def model_judged_rows(qa: Path) -> list[str]:
    """The spec and the expectation of each `subjects` row below `qa` that names
    one marked `visual: model`."""
    project = load_project(qa)
    return [
        f"{row.spec} {row.expect}"
        for row in project.config.subjects
        if project.specs[row.spec].frontmatter.expect[row.expect].visual == "model"
    ]


class SubjectRowsTest(unittest.TestCase):
    def test_no_row_names_an_expectation_that_a_model_judges(self) -> None:
        for app in ("conduit", "medusa"):
            with self.subTest(app=app):
                self.assertEqual(model_judged_rows(APPS / app / "qa"), [])

    def test_the_removed_row_put_back_is_found(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            qa = Path(tmp) / "qa"
            shutil.copytree(APPS / "conduit/qa", qa)
            config = qa / "config.yaml"
            text = config.read_text()
            self.assertEqual(text.count(NEXT), 1)
            config.write_text(text.replace(NEXT, REMOVED + NEXT))
            self.assertEqual(model_judged_rows(qa), ["update-settings-model 4"])


if __name__ == "__main__":
    unittest.main()
