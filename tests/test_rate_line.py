"""Each charge quotes its own line, not another line that happens to carry the same number."""
from advantaalogix_agent.agents.cost_extractor import rate_line

SHEET = "Agency Charges | 60\nOpen Inspection Charges | 60\nLoading / Unloading Charges | 60\nTHC | 300"


def test_the_line_with_the_same_name_and_rate_is_quoted():
    assert rate_line(SHEET, "Open Inspection Charges", "60") == "Open Inspection Charges | 60"
    assert rate_line(SHEET, "Loading / Unloading Charges", "60") == "Loading / Unloading Charges | 60"
    assert rate_line(SHEET, "Agency Charges", "60") == "Agency Charges | 60"
    assert rate_line(SHEET, "THC", "300") == "THC | 300"


def test_a_rate_is_not_matched_inside_a_longer_number():
    assert rate_line("THC | 3000", "THC", "300") == ""
