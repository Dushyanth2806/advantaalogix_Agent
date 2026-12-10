from fractions import Fraction

from advantaalogix_agent.services.checks_arith import _gap_insights, _line_names


def test_line_names():
    assert _line_names(["1", "2", "3", "4", "5"]) == "Lines 1-5"
    assert _line_names(["16"]) == "Line 16"
    assert _line_names(["1", "2", "16"]) == "Lines 1, 2 and 16"
    assert _line_names(["6-15"]) == "Lines 6-15"


def test_gaps_are_grouped_exactly_and_correct_lines_are_named():
    gaps = [(str(n), Fraction(8, 10)) for n in range(1, 6)] + [("16", Fraction(79, 100))]
    assert _gap_insights(gaps, ["6-15"]) == ["Lines 1-5 have an additional 0.8 kg each.",
                                             "Line 16 has an additional 0.79 kg.",
                                             "Lines 6-15 are calculated correctly."]
    assert _gap_insights([("2", Fraction(-1, 2))], []) == ["Line 2 has less by 0.5 kg."]
