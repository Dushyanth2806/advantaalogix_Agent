"""Write the synthetic cost-request emails in tests/cost_emls/. Every name, number and rate is INVENTED.

  python tests/make_cost_emls.py
  ALLOWED_SENDERS=owner@example.com python scripts/process_mailbox.py --mock-dir tests/cost_emls --dry-run
"""
from __future__ import annotations

import io
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "src"))
sys.path.insert(0, str(HERE.parent))

import openpyxl  # noqa: E402

from tests.doc_factory import text_pdf  # noqa: E402
from tests.eml_factory import make_eml  # noqa: E402

OUT = HERE / "cost_emls"


def xlsx_bytes(rows: list[list]) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Rates"
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def write(name: str, raw: bytes) -> None:
    OUT.mkdir(exist_ok=True)
    (OUT / name).write_bytes(raw)


def main() -> None:
    write("01_air_fob_text.eml", make_eml(
        message_id="<c1@example.com>", subject="Cost for air shipment, FOB",
        body=("Hi, please calculate the cost for this air shipment, FOB terms.\n"
              "Customer: Sample Traders Pvt Ltd. Commodity: LED lamps.\n"
              "From Shanghai airport to Hyderabad airport. Cargo ready 15-Dec-2026.\n"
              "Gross weight 142 kg, 6 cartons of 60 x 45 x 40 cm.\n\n"
              "Rates from the airline:\n"
              "Air freight USD 4.35 per kg, minimum USD 120 per shipment\n"
              "Fuel surcharge USD 0.55 per kg\n"
              "Security surcharge USD 0.12 per kg\n"
              "AWB fee USD 30 per shipment\n"
              "Delivery order Rs 3,500 per shipment\n"
              "Customs clearance at destination: Rs 4,000 per shipment\n"
              "Rates valid till 31/12/2026.")))

    sea_rows = [["Charge", "Basis", "Currency", "Rate"],
                ["Pickup from factory", "per container", "USD", 180],
                ["Export customs clearance", "per shipment", "USD", 60],
                ["Ocean freight", "per 40HC container", "USD", 1450],
                ["BAF", "per 40HC container", "USD", 120],
                ["THC", "per container", "INR", 11500],
                ["Detention", "at actuals", "", ""]]
    write("02_sea_fcl_exw_xlsx.eml", make_eml(
        message_id="<c2@example.com>", subject="FCL EXW cost - rates attached",
        body=("Please calculate the cost. Sea freight, full container, EXW (ex works) Ningbo.\n"
              "Customer Sample Traders. 2 x 40HC containers of ceramic tiles.\n"
              "Port of loading Ningbo, port of discharge Nhava Sheva.\n"
              "Our rate sheet is attached. GST at 18% applies to the THC only."),
        attachments=[("rates.xlsx", xlsx_bytes(sea_rows))]))

    tmp = Path(tempfile.mkdtemp(prefix="costpdf_"))
    pdf = text_pdf(tmp / "airline_rate_card.pdf", [[
        "AIRLINE RATE CARD - Shanghai (PVG) to Hyderabad (HYD)",
        "Air freight per kg:  Min USD 90 | -45 kg USD 6.20 | +45 kg USD 5.10 | +100 kg USD 4.60 | +300 kg USD 4.25",
        "Fuel surcharge USD 0.55 per kg. Security surcharge USD 0.12 per kg.",
        "Valid from 01/12/2026 to 15/12/2026."]]).read_bytes()
    write("03_air_slabs_pdf.eml", make_eml(
        message_id="<c3@example.com>", subject="Air cost with rate card",
        body="Air shipment FOB. Gross weight 120 kg, 4 cartons of 70 x 50 x 50 cm. Please calculate using the attached rate card.",
        attachments=[("airline_rate_card.pdf", pdf)]))

    write("04a_thread_first.eml", make_eml(
        message_id="<t1@example.com>", subject="Cost - air FOB",
        body=("Air freight FOB, gross weight 80 kg, 2 cartons of 50 x 50 x 50 cm.\n"
              "Air freight USD 5.00 per kg. AWB fee USD 25 per shipment.")))
    write("04b_thread_revision.eml", make_eml(
        message_id="<t2@example.com>", subject="Re: Cost - air FOB", in_reply_to="<t1@example.com>",
        references=["<t1@example.com>"],
        body=("Update: the airline has revised the air freight rate to USD 5.60 per kg. AWB fee unchanged.\n\n"
              "> Air freight USD 5.00 per kg. AWB fee USD 25 per shipment.")))

    write("05_unclear.eml", make_eml(
        message_id="<c5@example.com>", subject="Quote", body="Please quote the freight for the goods we discussed."))

    write("06_sea_lcl_two_currencies.eml", make_eml(
        message_id="<c6@example.com>", subject="LCL FOB cost",
        body=("Sea freight LCL, FOB Qingdao. 14 cartons, 3.2 CBM, gross weight 1,950 kg.\n"
              "Ocean freight USD 65 per W/M\nBAF USD 9 per W/M\n"
              "CFS charges INR 1,200 per CBM\nDelivery order INR 2,500 per BL\n"
              "Exchange rate for this shipment: 1 USD = 83.25 INR.")))
    print(f"wrote {len(list(OUT.glob('*.eml')))} files to {OUT}")


if __name__ == "__main__":
    main()
