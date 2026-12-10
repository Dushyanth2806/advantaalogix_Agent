"""Older workflow tests only need 'a clear request that is classified and waits'. SALES used to be that stand-in;
now that Phase 8 runs it, these tests replace the sales module with a stub that classifies and does nothing else."""
import pytest

from advantaalogix_agent.models.enums import EmailStatus, UseCase
from advantaalogix_agent.models.status import transition
from advantaalogix_agent.services import workflow
from advantaalogix_agent.services.sales_flow import SalesOutcome


@pytest.fixture
def sales_module_waits(monkeypatch):
    def stub(session, settings, llm, result, decision, docs, reply_fn):
        rec = result.record
        rec.use_case = UseCase.SALES
        transition(session, rec, EmailStatus.CLASSIFIED, actor="agent", reason=f"SALES {decision.confidence:.2f} route=MODULE")
        return SalesOutcome(None, "classified as SALES", None)
    monkeypatch.setattr(workflow, "run_sales", stub)
