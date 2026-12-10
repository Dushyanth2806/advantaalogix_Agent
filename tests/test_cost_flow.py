"""Phase 6 end to end: email in, cost calculation reply out, with a scripted stand-in for Claude."""
import email
import email.policy
from fractions import Fraction

import pytest
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from advantaalogix_agent.core.exceptions import ClaudeRefused
from advantaalogix_agent.gmail.mock_gateway import MockGateway
from advantaalogix_agent.models.enums import EmailStatus, QuotationStatus
from advantaalogix_agent.models.tables import ProcessingLog, EmailRecord, Quotation, QuotationLine
from advantaalogix_agent.schemas.cost import (CostContainer, CostDimension, CostExtraction, CostFact, CostRate)
from advantaalogix_agent.services.workflow import run_cycle

from .eml_factory import AGENT, OWNER, make_eml
from .fake_llm import ScriptedLLM, classification
from advantaalogix_agent.schemas.classification import Intent


@pytest.fixture
def settings(make_settings, tmp_path):
    return make_settings(allowed_senders=OWNER, agent_mailbox=AGENT, data_dir=tmp_path / "data")


@pytest.fixture
def factory(session):
    return sessionmaker(bind=session.get_bind(), expire_on_commit=False)


@pytest.fixture
def box(tmp_path):
    d = tmp_path / "mail"
    d.mkdir()
    return d


def put(box, name, raw):
    (box / f"{name}.eml").write_bytes(raw)


def rate(desc, value, basis="", cur="USD", message=1, **kw):
    return CostRate(description=desc, section=kw.pop("section", "Freight"), role=kw.pop("role", ""), rate=value, currency=cur,
                    basis=basis, minimum=kw.pop("minimum", ""), slab="", validity=kw.pop("validity", ""),
                    taxable=kw.pop("taxable", ""), option="", at_actuals=kw.pop("at_actuals", ""), message=message, page=1)


def fact(name, value, message=1):
    return CostFact(name=name, value=value, message=message, page=1)


BODY = ("Please calculate the cost. Air freight, FOB. Customer: Example Traders. Gross weight 100 kg, "
        "2 cartons of 50 x 50 x 50 cm. Air freight USD 5 per kg. AWB fee USD 25 per shipment. Valid until 31 Dec 2026.")


def body_extraction(**kw):
    return CostExtraction(
        facts=[fact("CUSTOMER", "Example Traders"), fact("GROSS_WEIGHT", "100 kg"), fact("INCOTERM", "FOB"),
               fact("VALIDITY", "Valid until 31 Dec 2026")],
        rates=[rate("Air freight", "5", "per kg", validity="Valid until 31 Dec 2026"), rate("AWB fee", "25", "per shipment")] + kw.get("extra", []),
        dimensions=[CostDimension(length="50", width="50", height="50", unit="cm", pieces="2", message=1, page=1)],
        containers=[], exchange_rates=[], notes=[])


def reply_text(gw, index=-1):
    msg = email.message_from_bytes(gw.sent[index][0], policy=email.policy.default)
    return msg, msg.get_body(preferencelist=("plain",)).get_content()


def test_cost_request_is_calculated_exactly_and_the_reply_goes_to_the_sender_only(factory, settings, box):
    put(box, "a", make_eml(message_id="<a@x>", subject="Cost please", body=BODY))
    llm = ScriptedLLM(classify=classification(Intent.COST), cost=body_extraction())
    gw = MockGateway(box)
    out = run_cycle(factory, gw, settings, llm)
    assert out[0].outcome == "new" and out[0].reply == "SENT" and "FULL" in out[0].reason
    msg, text = reply_text(gw)
    assert msg["To"] == OWNER and msg["Cc"] is None and msg["Bcc"] is None
    assert text.startswith("Here is the cost calculation.")
    assert "Total USD: USD 525" in text and "100 kg chargeable weight x USD 5.00 = USD 500.00" in text
    assert "Nobody has approved it" in text and text.rstrip().endswith("Regards,\nAdvantaaLogix")
    with factory() as s:
        rec = s.scalars(select(EmailRecord)).one()
        assert rec.status is EmailStatus.PROCESSED
        q = s.scalars(select(Quotation)).one()
        assert q.status is QuotationStatus.CALCULATED and q.mode == "AIR-FOB" and q.currency_totals == {"USD": "525"}
        lines = s.scalars(select(QuotationLine).where(QuotationLine.quotation_id == q.id)).all()
        assert sorted(ln.line_total for ln in lines) == [25, 500]
        assert all(ln.source_location for ln in lines)
        actions = [a.action for a in s.scalars(select(ProcessingLog))]
        assert "calculated" in actions


def test_a_rate_claude_invents_is_not_in_the_email_and_is_never_added(factory, settings, box):
    put(box, "a", make_eml(message_id="<a@x>", body=BODY))
    extra = [rate("Fuel surcharge", "7.25", "per kg")]            # not written anywhere in the email
    llm = ScriptedLLM(classify=classification(Intent.COST), cost=body_extraction(extra=extra))
    gw = MockGateway(box)
    run_cycle(factory, gw, settings, llm)
    _, text = reply_text(gw)
    assert "Total USD: USD 525" in text and "7.25" not in text.replace("(not found)", "")
    assert "Fuel surcharge" in text and "not clearly written in the email" in text
    assert text.startswith("This is a partial cost calculation")


def test_missing_information_gives_a_partial_calculation_and_awaiting_status(factory, settings, box):
    body = "Air freight FOB. Air freight USD 5 per kg."
    cost = CostExtraction(facts=[fact("INCOTERM", "FOB")], rates=[rate("Air freight", "5", "per kg")], dimensions=[],
                          containers=[], exchange_rates=[], notes=[])
    put(box, "a", make_eml(message_id="<a@x>", body=body))
    gw = MockGateway(box)
    run_cycle(factory, gw, settings, ScriptedLLM(classify=classification(Intent.COST), cost=cost))
    _, text = reply_text(gw)
    assert "What I need from you:" in text and "Missing: gross weight" in text
    with factory() as s:
        assert s.scalars(select(Quotation)).one().status is QuotationStatus.AWAITING_MISSING_INFO


def test_unknown_type_of_shipment_is_asked(factory, settings, box):
    cost = CostExtraction(facts=[], rates=[rate("Freight", "5", "per kg")], dimensions=[], containers=[],
                          exchange_rates=[], notes=[])
    put(box, "a", make_eml(message_id="<a@x>", body="Please quote. Freight USD 5 per kg."))
    gw = MockGateway(box)
    run_cycle(factory, gw, settings, ScriptedLLM(classify=classification(Intent.COST), cost=cost))
    _, text = reply_text(gw)
    assert text.startswith("I could not calculate a cost yet.") and "by air or by sea" in text


def test_a_later_message_in_the_same_thread_revises_the_rate_and_replaces_the_older_quotation(factory, settings, box):
    put(box, "a", make_eml(message_id="<a@x>", subject="Cost", body=BODY))
    revised = ("Sorry, the air freight rate is now USD 6 per kg. Everything else as before.")

    def script(user):
        if "MESSAGE 2" in user:
            c = body_extraction()
            c.rates[0].message = 1
            c.rates.append(rate("Air freight", "6", "per kg", message=2))
            return c
        return body_extraction()

    llm = ScriptedLLM(classify=classification(Intent.COST), cost=script)
    gw = MockGateway(box)
    run_cycle(factory, gw, settings, llm)
    put(box, "b", make_eml(message_id="<b@x>", subject="Re: Cost", body=revised, in_reply_to="<a@x>", references=["<a@x>"]))
    run_cycle(factory, gw, settings, llm)
    assert len(gw.sent) == 2
    _, text = reply_text(gw, -1)
    assert "Total USD: USD 625" in text                              # 100 x 6 + 25
    assert "was revised" in text and "earlier email" in text
    with factory() as s:
        quotes = s.scalars(select(Quotation).order_by(Quotation.id)).all()
        assert [q.status for q in quotes] == [QuotationStatus.SUPERSEDED, QuotationStatus.CALCULATED]


def test_the_second_message_is_given_the_first_and_quoted_text_is_removed(factory, settings, box):
    put(box, "a", make_eml(message_id="<a@x>", subject="Cost", body=BODY))
    llm = ScriptedLLM(classify=classification(Intent.COST), cost=lambda user: body_extraction())
    gw = MockGateway(box)
    run_cycle(factory, gw, settings, llm)
    put(box, "b", make_eml(message_id="<b@x>", subject="Re: Cost", in_reply_to="<a@x>", references=["<a@x>"],
                           body="Thanks.\n\n> Fuel surcharge USD 9 per kg\nOn Fri, 4 Dec 2026, Agent wrote:\nFuel surcharge USD 9 per kg"))
    run_cycle(factory, gw, settings, llm)
    second = llm.cost_calls[-1]
    assert "MESSAGE 1" in second and "MESSAGE 2" in second and "Air freight USD 5 per kg" in second
    assert "Fuel surcharge" not in second


def test_other_threads_are_never_used(factory, settings, box):
    put(box, "a", make_eml(message_id="<a@x>", subject="Cost one", body=BODY))
    llm = ScriptedLLM(classify=classification(Intent.COST), cost=lambda user: body_extraction())
    gw = MockGateway(box)
    run_cycle(factory, gw, settings, llm)
    put(box, "b", make_eml(message_id="<b@x>", subject="Cost two", body="A different shipment. Air freight FOB please quote."))
    run_cycle(factory, gw, settings, llm)
    assert "MESSAGE 1" in llm.cost_calls[-1] and "MESSAGE 2" not in llm.cost_calls[-1]
    assert "Air freight USD 5 per kg" not in llm.cost_calls[-1]


def test_claude_refusing_means_the_sender_is_told_and_nothing_is_calculated(factory, settings, box):
    def refuse(user):
        raise ClaudeRefused("refused")

    put(box, "a", make_eml(message_id="<a@x>", body=BODY))
    gw = MockGateway(box)
    out = run_cycle(factory, gw, settings, ScriptedLLM(classify=classification(Intent.COST), cost=refuse))
    assert out[0].outcome == "new"
    _, text = reply_text(gw)
    assert "could not read the request reliably" in text
    with factory() as s:
        assert s.scalars(select(Quotation)).all() == []
        assert s.scalars(select(EmailRecord)).one().status is EmailStatus.PROCESSED


def test_a_failed_second_check_sends_no_calculation(factory, settings, box, monkeypatch):
    from advantaalogix_agent.services import cost_flow
    monkeypatch.setattr(cost_flow, "verify", lambda result: ["the USD total does not equal the sum of its lines"])
    put(box, "a", make_eml(message_id="<a@x>", body=BODY))
    gw = MockGateway(box)
    run_cycle(factory, gw, settings, ScriptedLLM(classify=classification(Intent.COST), cost=body_extraction()))
    _, text = reply_text(gw)
    assert "second, separate check did not agree" in text and "Total USD" not in text
    with factory() as s:
        assert s.scalars(select(Quotation)).all() == []


def test_air_attachment_rates_are_read_from_the_attachment_page(factory, settings, box, tmp_path):
    from .doc_factory import text_pdf
    pdf = text_pdf(tmp_path / "rates.pdf", [["Rate sheet. Air freight USD 5 per kg. AWB fee USD 25 per shipment.",
                                              "More readable text so the page is not treated as a scan."]]).read_bytes()
    put(box, "a", make_eml(message_id="<a@x>", body="Air freight FOB. Gross weight 100 kg, 2 cartons of 50 x 50 x 50 cm. Rates attached.",
                           attachments=[("rates.pdf", pdf)]))
    cost = CostExtraction(
        facts=[fact("GROSS_WEIGHT", "100 kg"), fact("INCOTERM", "FOB")],
        rates=[CostRate(description="Air freight", section="Freight", role="", rate="5", currency="USD", basis="per kg", minimum="",
                        slab="", validity="", taxable="", option="", at_actuals="", message=1, page=1),
               CostRate(description="AWB fee", section="Freight", role="", rate="25", currency="USD", basis="per shipment", minimum="",
                        slab="", validity="", taxable="", option="", at_actuals="", message=1, page=1)],
        dimensions=[CostDimension(length="50", width="50", height="50", unit="cm", pieces="2", message=1, page=1)],
        containers=[], exchange_rates=[], notes=[])
    gw = MockGateway(box)
    run_cycle(factory, gw, settings, ScriptedLLM(classify=classification(Intent.COST), cost=cost))
    _, text = reply_text(gw)
    assert "Total USD: USD 525" in text and "attachment rates.pdf, page 1" in text


def test_the_rate_is_credited_to_the_attachment_row_even_when_the_email_text_names_the_charge(factory, settings, box, tmp_path):
    from .doc_factory import text_pdf
    pdf = text_pdf(tmp_path / "rates.pdf", [["THC INR 11500 per container",
                                              "More readable text so the page is not treated as a scan."]]).read_bytes()
    put(box, "a", make_eml(message_id="<a@x>", body="Sea freight, 1 x 40HC container, FOB. Please add the THC from the attachment.",
                           attachments=[("rates.pdf", pdf)]))
    cost = CostExtraction(
        facts=[fact("INCOTERM", "FOB")],
        rates=[CostRate(description="THC", section="Destination", role="", rate="11500", currency="INR", basis="per container",
                        minimum="", slab="", validity="", taxable="", option="", at_actuals="", message=1, page=1)],
        dimensions=[], containers=[CostContainer(count="1", container_type="40HC", message=1, page=1)],
        exchange_rates=[], notes=[])
    gw = MockGateway(box)
    run_cycle(factory, gw, settings, ScriptedLLM(classify=classification(Intent.COST), cost=cost))
    _, text = reply_text(gw)
    assert "attachment rates.pdf, page 1" in text and "INR 11,500.00" in text


def test_a_follow_up_in_a_cost_thread_is_told_to_the_classifier(factory, settings, box):
    from advantaalogix_agent.schemas.classification import EmailClassification
    seen = []

    class Spy(ScriptedLLM):
        def parse(self, **kw):
            if kw["schema"] is EmailClassification:
                seen.append(kw["user"])
            return super().parse(**kw)

    put(box, "a", make_eml(message_id="<a@x>", subject="Cost", body=BODY))
    llm = Spy(classify=classification(Intent.COST), cost=lambda user: body_extraction())
    gw = MockGateway(box)
    run_cycle(factory, gw, settings, llm)
    put(box, "b", make_eml(message_id="<b@x>", subject="Re: Cost", body="Rate is now 6.", in_reply_to="<a@x>", references=["<a@x>"]))
    run_cycle(factory, gw, settings, llm)
    assert "THREAD:" not in seen[0] and "classified as: COST" in seen[1]


def test_a_partial_calculation_schedules_missing_info_reminders_to_the_sender(factory, settings, box):
    from advantaalogix_agent.models.tables import ReminderJob
    cost = CostExtraction(facts=[fact("INCOTERM", "FOB")], rates=[rate("Air freight", "5", "per kg")], dimensions=[],
                          containers=[], exchange_rates=[], notes=[])
    put(box, "a", make_eml(message_id="<a@x>", body="Air freight FOB. Air freight USD 5 per kg."))
    run_cycle(factory, MockGateway(box), settings, ScriptedLLM(classify=classification(Intent.COST), cost=cost))
    with factory() as s:
        jobs = s.scalars(select(ReminderJob)).all()
        assert [j.kind for j in jobs] == ["MISSING_INFO"] * 3 and {j.to_address for j in jobs} == {OWNER}
