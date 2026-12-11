"""December landing-page regressions: trial, pricing scope and preview honesty."""
from pathlib import Path
import json

SITE = Path("site/index.html")

def test_trial_is_optional_and_core_stays_available():
    page = SITE.read_text(encoding="utf-8")
    for phrase in ("Start 14-Day Trial", "14 days", "Core dictation remains free",
                   "Your settings, snippets, profiles, vocabulary and history are preserved",
                   "No payment card is needed"):
        assert phrase in page

def test_trial_is_not_a_purchasable_edition():
    page = SITE.read_text(encoding="utf-8")
    assert 'data-edition="trial"' not in page
    assert 'id="trial-heading"' in page

def test_platform_preview_honesty():
    page = SITE.read_text(encoding="utf-8")
    assert "Windows desktop editions" in page
    assert "Android" in page and "Recovery preview" in page
    assert "physical-device microphone and insertion tests are still pending" in page
    assert "feature and license parity are not promised" in page
    manifest = json.loads(Path("site/data/releases.json").read_text(encoding="utf-8"))
    linux = manifest["platforms"]["linux"]
    assert linux["channel"] == "preview"
    if linux["available"]:
        assert linux["known_limitations_url"] == "/linux/"
