"""The public pricing page must agree with commercial_config — no drift."""

import pathlib
import re

import commercial_config as cc

SITE = pathlib.Path("site/index.html")
STUDIO = pathlib.Path("site/ROAR-modern-studio.html")


def _html():
    return SITE.read_text(encoding="utf-8")


def _card_blocks():
    """Each pricing card's own chunk of HTML, keyed by nothing — just a list."""
    return re.split(r'<div class="tier', _html())[1:]


def _block_for(display_name):
    return next(b for b in _card_blocks() if display_name in b)


def test_only_public_editions_have_pricing_cards():
    names = re.findall(r"<h3>(ROAR (?:Core|Pro|Developer|Supporter))</h3>", _html())
    assert names == [cc.PRICING[key]["display_name"] for key in ("core", "pro", "developer")]


def test_supporter_is_absent_from_public_pricing_and_checkout():
    for path in (SITE, STUDIO):
        html = path.read_text(encoding="utf-8")
        assert "supporter" not in html.lower(), path
        assert "$49" not in html and "$99" not in html, path


def test_price_belongs_to_the_right_card():
    for key in ("pro", "developer"):
        edition = cc.PRICING[key]
        assert f"${edition['price_usd']}" in _block_for(edition["display_name"])
    core = _block_for("ROAR Core")
    assert "Free" in core
    assert "$" not in core.split("<ul>")[0]


def test_core_card_leads_to_the_download_not_a_purchase():
    core = _block_for("ROAR Core")
    assert "data-edition" not in core
    assert "Download ROAR" in core
    assert 'id="tier-download" href="#download"' in core


def test_both_recommendation_labels_present():
    assert "Best for most people" in _block_for("ROAR Pro")
    assert "Best for developers" in _block_for("ROAR Developer")


def test_trust_copy_present():
    html = _html()
    for phrase in ("One payment. No subscription.", "No account required",
                   "No cloud transcription", "No telemetry",
                   "Offline license verification",
                   "Your purchased version keeps working",
                   "Includes all v1.x updates",
                   "Optional paid major upgrades may happen later"):
        assert phrase in html, phrase


def test_every_paid_card_states_v1x_updates():
    for edition in ("ROAR Pro", "ROAR Developer"):
        assert "All v1.x updates included" in _block_for(edition), edition


def test_no_stripe_secrets_in_the_page():
    html = _html()
    for forbidden in ("sk_live", "sk_test", "whsec_", "STRIPE_SECRET"):
        assert forbidden not in html, forbidden
