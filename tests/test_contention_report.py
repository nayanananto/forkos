"""Timing invariants for predeclared contention scoring."""

import pytest

from benchmarks.contention_report import paired, settle


@pytest.mark.parametrize(
    ("trace", "expected", "early"),
    [
        ("000000000000", 4, 4),
        ("110000000000", 8, 8),
        ("001100000000", 12, 4),
        ("000000000100", None, 4),
        ("111111111100", None, 24),
        ("111111111000", 22, 22),
        ("111111111111", None, None),
    ],
)
def test_final_streak(trace, expected, early):
    def measured(step):
        inputs = [
            {"failed": ["min_fps"] if c == "1" else [], "time": 100 + step * i}
            for i, c in enumerate(trace, 1)
        ]
        return settle(inputs, 100)

    result = measured(2)
    assert result["settled_s"] == expected
    assert result["first_s"] == early
    assert result["score_s"] == (expected or 30)
    assert measured(16)["score_s"] == 30 and not measured(16)["success"]


def test_compare_matching_trials():
    r = {"round": 1, "load": "normal", "success": True, "settled_window": 4}
    f = {**r, "success": False, "settled_window": None}
    assert paired([r], [r])["same_window_or_both_failed"] == 1
    assert paired([r], [f])["adaptive_earlier"] == 1
    assert paired([f], [r])["other_earlier"] == 1
    assert paired([f], [f])["both_failed"] == 1
    with pytest.raises(ValueError, match="Unpaired"):
        paired([r], [{**f, "round": 2}])
