"""The HSN question is answered from the codes in the sender's own attachment, never with the generic checklist."""
import email
import email.policy
import io

import openpyxl
import pytest
from sqlalchemy.orm import sessionmaker

from advantaalogix_agent.gmail.mock_gateway import MockGateway
from advantaalogix_agent.schemas.classification import Intent
from advantaalogix_agent.services.hsn_list import hsn_in_material
from advantaalogix_agent.services.workflow import run_cycle

from .eml_factory import AGENT, OWNER, make_eml
from .fake_llm import ScriptedLLM, classification
from .test_service_flow import ex

ROWS = [["S. No.", "Description", "Quantity", "Maximum Price", "Standard Price", "HSN Code", "GST Rate"],
        ["1", "Widget alpha", "1", "100", "80", "84243000", "18"],
        ["1", "Widget beta", "1", "50", "40", "84243000", "18"],
        ["2", "Gadget gamma", "1", "20", "15", "39269099", "18"],
        ["3", "Bad code item", "1", "20", "15", "12", "18"]]


def workbook(tmp_path, name="list.xlsx"):
    wb = openpyxl.Workbook()
    ws = wb.active
    for r in ROWS:
        ws.append(r)
    p = tmp_path / name
    wb.save(p)
    return p


def test_distinct_valid_codes_are_listed_with_the_names_from_the_document(tmp_path):
    p = workbook(tmp_path)
    got = hsn_in_material([(p, "list.xlsx")], [])
    assert [e.code for e in got] == ["84243000", "39269099"]          # the invalid code "12" is not listed
    assert got[0].count == 2 and got[0].names == ["Widget alpha", "Widget beta"]


def test_codes_written_in_the_email_are_found_and_a_year_is_not_a_code():
    got = hsn_in_material([], [], "Please describe HSN 8424 3000 and 85081900. See you in 2026.")
    assert [e.code for e in got] == ["84243000", "85081900"]


@pytest.fixture
def settings(make_settings, tmp_path):
    return make_settings(allowed_senders=OWNER, agent_mailbox=AGENT, data_dir=tmp_path / "data")


def text_of(gw):
    msg = email.message_from_bytes(gw.sent[-1][0], policy=email.policy.default)
    return msg.get_body(preferencelist=("plain",)).get_content()


def send(session, settings, tmp_path, attachments, web=None):
    box = tmp_path / "mail"
    box.mkdir()
    (box / "a.eml").write_bytes(make_eml(message_id="<h1@x>", subject="HSN", attachments=attachments,
                                         body="I want you to give me the description for all the HSN codes in this document"))
    gw = MockGateway(box)
    service = ex(category="Documentation", summary="The sender wants the description of the HSN codes in the document.",
                 customer_name="", customer_email="", references=[], asks=[], deadlines=[], suggested_reply="",
                 information_request="give me the description for all the HSN codes in this document",
                 asks_about_hsn=True)
    llm = ScriptedLLM(classify=classification(Intent.SERVICE), service=service, web=web)
    run_cycle(sessionmaker(bind=session.get_bind(), expire_on_commit=False), gw, settings, llm)
    return text_of(gw)


def test_the_reply_lists_the_codes_from_the_attachment_and_has_no_document_checklist(session, settings, tmp_path):
    body = send(session, settings, tmp_path, [("list.xlsx", workbook(tmp_path).read_bytes())])
    assert "I found 2 different HSN codes" in body
    assert "84243000 - 2 lines: Widget alpha; Widget beta" in body and "39269099 - 1 line: Gadget gamma" in body
    assert "switched off" in body and "from memory" in body
    assert "DOCUMENT CHECKLIST" not in body and "no document or list of HSN codes" not in body.lower()
    assert body.rstrip().endswith("Regards,\nAdvantaaLogix")


def test_with_no_attachment_the_reply_says_so_and_asks_for_the_codes(session, settings, tmp_path):
    body = send(session, settings, tmp_path, [])
    assert "I could not find any HSN codes" in body and "paste the HSN codes as text" in body
    assert "DOCUMENT CHECKLIST" not in body


def test_the_description_column_is_preferred_over_a_product_group_column(tmp_path):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Product Group", "Description", "Qty", "Maximum Price", "Standard Price", "HSN Code", "GST Rate"])
    ws.append(["Group one", "Item alpha", "1", "10", "8", "84243000", "18"])
    ws.append(["", "Item beta", "1", "10", "8", "84243000", "18"])
    p = tmp_path / "g.xlsx"
    wb.save(p)
    assert hsn_in_material([(p, "g.xlsx")], [])[0].names == ["Item alpha", "Item beta"]


def test_a_second_sheet_without_a_header_row_is_still_read(tmp_path):
    from advantaalogix_agent.services.hsn_list import _from_tables
    from advantaalogix_agent.services.price_list_checks import RawTable
    head = ["Product Group", "Description", "Qty", "Maximum Price", "Standard Price", "HSN Code", "GST Rate"]
    tables = [RawTable("f, page 1", [head, ["G", "Item one", "1", "10", "8", "84243000", "18"]]),
              RawTable("f, page 2", [["G", "Item two", "1", "10", "8", "85369090", "18"]])]
    found = {}
    _from_tables(tables, found, "f")
    assert list(found) == ["84243000", "85369090"] and found["85369090"].names == ["Item two"]


PAGE = ("Tariff Item\tDescription of Goods\tUnit\tRate of Duty\tImport Policy\n"
        "8424\tMECHANICAL APPLIANCES FOR PROJECTING LIQUIDS\n"
        "84243000\tSteam or sand blasting machines and similar jet projecting machines\tNOS\t7.5%\tFree\n"
        "39269099\tOther articles of plastics\tKGS\t10%\tFree\n")


class Fetcher:
    def __init__(self, outcome="OK"):
        self.calls, self.outcome = [], outcome

    def lookup(self, url, reference):
        import datetime as dt
        from advantaalogix_agent.services.browser import PageResult
        self.calls.append(reference)
        if self.outcome != "OK":
            return PageResult(self.outcome, url, reason="the page asked for a security check ('captcha')")
        return PageResult("OK", url, text=PAGE, retrieved_at=dt.datetime(2026, 12, 8, 8, 0, tzinfo=dt.timezone.utc))


def official(user):
    from advantaalogix_agent.schemas.hsn import OfficialItem
    if "84243000" in user:
        return OfficialItem(found=True, heading_text="MECHANICAL APPLIANCES FOR PROJECTING LIQUIDS", subheading_text="",
                            item_text="Steam or sand blasting machines and similar jet projecting machines", duty_lines=[])
    # for any other code Claude (wrongly) copies the line of a DIFFERENT code from the page
    return OfficialItem(found=True, heading_text="MECHANICAL APPLIANCES FOR PROJECTING LIQUIDS", subheading_text="",
                        item_text="Steam or sand blasting machines and similar jet projecting machines", duty_lines=[])


def lookup_settings(make_settings, tmp_path, **kw):
    return make_settings(allowed_senders=OWNER, agent_mailbox=AGENT, data_dir=tmp_path / "data",
                         icegate_enabled=True, **kw)


def test_official_descriptions_are_copied_from_icegate_and_another_codes_line_is_refused(session, make_settings, tmp_path, monkeypatch):
    from advantaalogix_agent.schemas.hsn import OfficialItem
    fetcher = Fetcher()
    monkeypatch.setattr("advantaalogix_agent.services.service_flow.make_fetcher", lambda s: fetcher)
    body = send(session, lookup_settings(make_settings, tmp_path), tmp_path, [("list.xlsx", workbook(tmp_path).read_bytes())],
                web={OfficialItem: official})
    assert fetcher.calls == ["84243000", "39269099"]                  # each distinct code looked up once
    assert "Official description (ICEGATE, read 08-Dec-2026 08:00 UTC): " in body
    assert "Steam or sand blasting machines and similar jet projecting machines" in body
    assert body.count("Steam or sand blasting machines and similar jet projecting machines") == 1   # not repeated for 39269099
    assert "does not belong to this code" in body
    assert "I did not write any description from memory" in body and "DOCUMENT CHECKLIST" not in body


def test_a_blocked_icegate_page_is_reported_and_nothing_is_guessed(session, make_settings, tmp_path, monkeypatch):
    monkeypatch.setattr("advantaalogix_agent.services.service_flow.make_fetcher", lambda s: Fetcher("BLOCKED"))
    body = send(session, lookup_settings(make_settings, tmp_path), tmp_path, [("list.xlsx", workbook(tmp_path).read_bytes())])
    assert "I could not read it from ICEGATE" in body and "security check" in body
    assert "No official description could be read, so none is given" in body


def test_only_the_first_codes_are_looked_up_and_the_rest_say_so(session, make_settings, tmp_path, monkeypatch):
    from advantaalogix_agent.schemas.hsn import OfficialItem
    fetcher = Fetcher()
    monkeypatch.setattr("advantaalogix_agent.services.service_flow.make_fetcher", lambda s: fetcher)
    body = send(session, lookup_settings(make_settings, tmp_path, icegate_max_codes=1), tmp_path,
                [("list.xlsx", workbook(tmp_path).read_bytes())], web={OfficialItem: official})
    assert fetcher.calls == ["84243000"]
    assert "NOT looked up for 1 code: 39269099" in body and "At most 1 different codes" in body
