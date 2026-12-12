import time

import overlay


def test_bar_heights_padding_and_floor():
    assert overlay.bar_heights([], n=4, h=28) == [2, 2, 2, 2]
    out = overlay.bar_heights([0.0, 1.0], n=4, h=28)
    assert out == [2, 2, 2, 28]


def test_bar_heights_takes_most_recent():
    out = overlay.bar_heights([1.0] + [0.0] * 10, n=4, h=20)
    assert out == [2, 2, 2, 2]


def test_recovery_menu_explains_retry_only_when_it_is_safe():
    blocked = [action for _label, action in overlay.menu_actions("recovery", False)]
    assert blocked[:2] == ["copy_recovery", "discard_recovery"]
    assert "retry_help" not in blocked
    retryable = [action for _label, action in overlay.menu_actions("recovery", True)]
    assert retryable[:3] == ["copy_recovery", "discard_recovery", "retry_help"]
    assert "cancel" in [action for _label, action in overlay.menu_actions("recording")]


def test_tail_text():
    assert overlay.tail_text("short") == "short"
    long = "word " * 30
    out = overlay.tail_text(long, max_chars=20)
    assert len(out) == 20 and out.startswith("…")
    assert overlay.tail_text("  spaced   out  ") == "spaced out"


def test_overlay_lifecycle_smoke():
    ov = overlay.Overlay()
    ov.start()
    deadline = time.time() + 10
    while time.time() < deadline and not ov.available:
        time.sleep(0.1)
    assert ov.available
    ov.show_recording()
    for i in range(30):
        ov.push_level(i / 30)
    ov.set_partial("hello streaming world")
    time.sleep(0.3)          # a few ticks render
    ov.show_transcribing()
    ov.hide()
    ov.stop()
    time.sleep(0.3)          # clean shutdown, no exceptions


def test_new_geometry_constants():
    assert (overlay.W, overlay.H) == (360, 44)
    assert overlay.N_BARS == 12 and overlay.BAR_AREA_H == 20


def test_bar_cluster_x_left_when_text_centered_when_not():
    assert overlay.bar_cluster_x(True) == 18
    # cluster = 12 bars * 7px step - 3px trailing gap = 81px
    assert overlay.bar_cluster_x(False) == (overlay.W - 81) // 2


def test_bar_heights_new_defaults():
    out = overlay.bar_heights([1.0] * 12)
    assert len(out) == 12 and max(out) == 20


def test_fit_tail_clamps_to_pixel_budget():
    measure = lambda s: len(s) * 10  # fake font: 10px per char
    assert overlay.fit_tail("short", 100, measure) == "short"
    out = overlay.fit_tail("abcdefghijklmnop", 100, measure)  # 160px -> clamp
    assert measure(out) <= 100
    assert out.startswith("…") and out.endswith("p")  # newest words kept
    assert overlay.fit_tail("xy", 10, measure) == "xy"  # floor: never < 2 chars
