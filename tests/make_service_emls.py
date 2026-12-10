"""Write synthetic forwarded customer emails in tests/service_emls/ (all invented).
  python tests/make_service_emls.py
  ALLOWED_SENDERS=owner@example.com python scripts/process_mailbox.py --mock-dir tests/service_emls --dry-run
"""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "src"))
sys.path.insert(0, str(HERE.parent))
from tests.eml_factory import make_eml  # noqa: E402

OUT = HERE / "service_emls"
OUT.mkdir(exist_ok=True)
(OUT / "01_booking_change.eml").write_bytes(make_eml(
    message_id="<s1@example.com>", subject="Fwd: Change of sailing, booking BK-4471",
    body=("Please look at this customer email.\n\n---------- Forwarded message ----------\n"
          "From: Priya <priya@sampletraders.example>\nSubject: Change of sailing\n\n"
          "Dear team, we are Sample Traders Pvt Ltd. Please move booking BK-4471 to the next available sailing "
          "from Nhava Sheva, and tell us the new cut-off. We need confirmation by 20-Dec-2026. Regards, Priya")))
(OUT / "02_bank_details.eml").write_bytes(make_eml(
    message_id="<s2@example.com>", subject="Fwd: Payment and new bank account",
    body=("FYI from a customer.\n\n---------- Forwarded message ----------\nFrom: Accounts <accounts@othertraders.example>\n\n"
          "Hello, we paid invoice INV-2031 yesterday. Please confirm you received it. Also please update our records "
          "with our new bank account for refunds.")))
(OUT / "03_where_is_my_cargo.eml").write_bytes(make_eml(
    message_id="<s3@example.com>", subject="Fwd: Where is my shipment?",
    body=("Customer asking, please advise.\n\n---------- Forwarded message ----------\nFrom: Ravi <ravi@gadgetsco.example>\n\n"
          "Hi, our shipment on BL MAEU123456789 left Shanghai two weeks ago. Where is it now and when will it reach Chennai?")))
print("written")
