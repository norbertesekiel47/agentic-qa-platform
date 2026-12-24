"""The first baselines of an explored script's `pixel_diff` checks (ADR-0024's
#369 amendment; DATA_MODEL §7, "Making a baseline"): the crops one confirmation
takes, held in memory only, and the script pinned to them once it passed.
`publication.publish` alone writes them to disk."""

import hashlib
import platform
from dataclasses import dataclass, field

from aqa_core.compiled import CompiledScript, MadeOn, PixelDiff
from aqa_core.compiler import pinned_baselines
from playwright.async_api import Browser

from aqa_runner.screenshots import Screenshot


@dataclass
class FirstBaselines:
    """What one confirmation captures: each `pixel_diff` check's crop by its
    ID, and the browser it launched to take them, by name and version. One
    that didn't pass takes its crops with it: every confirmation has its
    own."""

    crops: dict[str, Screenshot] = field(default_factory=dict)
    browser: str = ""

    def launched(self, browser: Browser) -> None:
        self.browser = f"chromium {browser.version}"

    def take(self, check: PixelDiff, crop: Screenshot) -> None:
        """Keep `check`'s crop (`evaluation.Evaluation.first_crop`)."""
        self.crops[check.id] = crop

    def pinned(self, script: CompiledScript) -> CompiledScript:
        """`script` with each `pixel_diff` pinned to its crop and naming the
        OS and browser it was made on, never the host
        (`compiler.pinned_baselines`)."""
        digests = {
            check_id: f"sha256:{hashlib.sha256(crop.png).hexdigest()}"
            for check_id, crop in self.crops.items()
        }
        made_on = MadeOn(
            os=f"{platform.system()} {platform.release()} {platform.machine()}",
            browser=self.browser,
        )
        return pinned_baselines(script, digests, made_on)
