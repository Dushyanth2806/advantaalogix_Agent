"""Synthetic forwarded sales enquiries in tests/sales_emls/ (all invented).
  python tests/make_sales_emls.py
  ALLOWED_SENDERS=owner@example.com python scripts/process_mailbox.py --mock-dir tests/sales_emls --dry-run
"""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "src"))
sys.path.insert(0, str(HERE.parent))
from tests.eml_factory import make_eml  # noqa: E402

OUT = HERE / "sales_emls"
OUT.mkdir(exist_ok=True)
(OUT / "01_complete.eml").write_bytes(make_eml(
    message_id="<l1@example.com>", subject="Fwd: Shipping enquiry",
    body=("New lead, please follow up.\n\n---------- Forwarded message ----------\nFrom: Ravi <ravi@gadgetsco.example>\n\n"
          "Hi, Gadgetsco Pvt Ltd here. We want to ship 12 pallets of electronic goods from Shenzhen to Chennai by sea freight, "
          "FOB terms. Cargo will be ready by 10-Jan-2027. Please also arrange customs clearance. Regards, Ravi")))
(OUT / "02_vague.eml").write_bytes(make_eml(
    message_id="<l2@example.com>", subject="Fwd: Interested in your services",
    body=("Lead from the expo.\n\n---------- Forwarded message ----------\nFrom: Meena <meena@brightfoods.example>\n\n"
          "Hello, we export spices and are looking for a reliable forwarder. Can you help us ship to Dubai? Thanks, Meena, Bright Foods")))
print("written")
