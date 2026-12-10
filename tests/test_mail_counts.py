import asyncio
import datetime as dt

import pytest
import socketio
from aiohttp.test_utils import TestServer
from sqlalchemy.orm import sessionmaker

from advantaalogix_agent.core.exceptions import ConfigError
from advantaalogix_agent.models.base import utc_now
from advantaalogix_agent.models.enums import EmailStatus
from advantaalogix_agent.models.status import _ALLOW_WRITE
from advantaalogix_agent.models.tables import EmailRecord, OutgoingMessage
from advantaalogix_agent.services.counts_server import build_feed
from advantaalogix_agent.services.mail_counts import counts_by_person, person_detail

NOW = dt.datetime(2026, 12, 9, 12, 0, tzinfo=dt.timezone.utc)


def mail(session, n, sender, status, days_ago=0):
    token = _ALLOW_WRITE.set(True)                  # test data only: real code changes status with transition()
    try:
        session.add(EmailRecord(gmail_id=f"g{n}", sender=sender, status=status, subject="SECRET SUBJECT",
                                created_at=NOW - dt.timedelta(days=days_ago)))
    finally:
        _ALLOW_WRITE.reset(token)


def out(session, to, outcome="SENT", kind="verification_report", days_ago=0):
    session.add(OutgoingMessage(to_address=to, kind=kind, outcome=outcome, subject="SECRET SUBJECT", created_at=NOW - dt.timedelta(days=days_ago)))


@pytest.fixture
def filled(session):
    for i, (who, st, ago) in enumerate([("a@x.com", EmailStatus.PROCESSED, 0), ("A@x.com", EmailStatus.PROCESSED, 0),
                                        ("a@x.com", EmailStatus.DUPLICATE, 1), ("a@x.com", EmailStatus.FAILED, 10),
                                        ("b@y.com", EmailStatus.PROCESSED, 40), ("b@y.com", EmailStatus.RECEIVED, 0)]):
        mail(session, i, who, st, ago)
    mail(session, 90, None, EmailStatus.IGNORED)                       # an unlisted sender: no address is kept
    mail(session, 91, None, EmailStatus.IGNORED, 5)
    out(session, "a@x.com"); out(session, "a@x.com", kind="reminder"); out(session, "a@x.com", "DRAFT_PREPARED", days_ago=2)
    out(session, "B@y.com", days_ago=40); out(session, "b@y.com", "BLOCKED")
    session.flush()
    return session


def person(result, address):
    return next(p for p in result["people"] if p["address"] == address)


def test_both_sides_are_counted_per_person_and_addresses_are_merged_by_case(filled):
    r = counts_by_person(filled, "all", NOW)
    a, b = person(r, "a@x.com"), person(r, "b@y.com")
    assert a["sent_to_agent"]["total"] == 4 and a["sent_to_agent"]["processed"] == 2 and a["sent_to_agent"]["duplicate"] == 1
    assert a["sent_to_agent"]["failed"] == 1 and a["received_from_agent"]["total"] == 3
    assert a["received_from_agent"]["sent"] == 2 and a["received_from_agent"]["draft_prepared"] == 1
    assert a["received_from_agent"]["by_kind"] == {"verification_report": 2, "reminder": 1}
    assert b["sent_to_agent"]["total"] == 2 and b["sent_to_agent"]["in_progress"] == 1
    assert b["received_from_agent"]["sent"] == 1 and b["received_from_agent"]["blocked"] == 1
    t = r["totals"]
    assert t["people"] == 2 and t["mails_sent_to_agent"] == 6 and t["mails_received_from_agent"] == 3 and t["drafts_not_sent"] == 1
    assert t["ignored_from_unlisted_senders"] == 2
    assert [p["address"] for p in r["people"]] == ["a@x.com", "b@y.com"]                  # most active first
    assert "SECRET SUBJECT" not in str(r) and None not in [p["address"] for p in r["people"]]


def test_periods_limit_the_count(filled):
    assert person(counts_by_person(filled, "today", NOW), "a@x.com")["sent_to_agent"]["total"] == 2
    r7 = counts_by_person(filled, "7d", NOW)
    assert person(r7, "a@x.com")["sent_to_agent"]["total"] == 3 and r7["totals"]["ignored_from_unlisted_senders"] == 2
    r30 = counts_by_person(filled, "30d", NOW)
    assert person(r30, "a@x.com")["sent_to_agent"]["total"] == 4 and person(r30, "b@y.com")["sent_to_agent"]["total"] == 1
    assert counts_by_person(filled, "nonsense", NOW)["period"] == "all"                    # unknown period falls back safely


def test_person_detail_lists_references_without_any_content(filled):
    d = person_detail(filled, "  A@X.com ", "all", now=NOW)
    assert d["address"] == "a@x.com" and d["counts"]["sent_to_agent"]["total"] == 4 and len(d["items"]) == 7
    assert {i["direction"] for i in d["items"]} == {"to_agent", "from_agent"}
    assert all(i["reference"].startswith(("EM-", "OUT-")) for i in d["items"]) and "SECRET" not in str(d)
    assert person_detail(filled, "a@x.com", "all", limit=3, now=NOW)["truncated"] is True
    assert person_detail(filled, "nobody@z.com")["items"] == []


def test_the_feed_refuses_to_start_without_a_token(make_settings, session):
    with pytest.raises(ConfigError, match="COUNTS_SOCKET_TOKEN"):
        build_feed(make_settings(), lambda: session)


def test_live_feed_checks_the_token_sends_counts_and_pushes_changes(make_settings, tmp_path):
    from advantaalogix_agent.models.base import create_all, make_engine
    engine = make_engine(f"sqlite:///{tmp_path / 'feed.db'}")                  # a file: the feed reads it from another thread
    create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as s:
        mail(s, 1, "a@x.com", EmailStatus.PROCESSED); out(s, "a@x.com"); s.commit()
    settings = make_settings(counts_socket_token="secret-token-123", counts_socket_poll_seconds=1)

    async def scenario():
        feed = build_feed(settings, factory)
        server = TestServer(feed.app)
        await server.start_server()
        url = f"http://127.0.0.1:{server.port}"
        try:
            for bad in (None, {}, {"token": "wrong"}):                         # no token, empty, wrong: refused
                client = socketio.AsyncClient()
                with pytest.raises(socketio.exceptions.ConnectionError):
                    await client.connect(url, auth=bad)
            client = socketio.AsyncClient()
            seen = asyncio.Queue()

            @client.on("counts")
            async def _(snapshot):
                await seen.put(snapshot)
            await client.connect(url, auth={"token": "secret-token-123"})
            first = await asyncio.wait_for(seen.get(), 5)                       # the snapshot arrives on connect
            assert person(first, "a@x.com")["sent_to_agent"]["total"] == 1 and person(first, "a@x.com")["received_from_agent"]["sent"] == 1
            asked = await client.call("get_counts", {"period": "30d"}, timeout=5)
            assert asked["period"] == "30d" or asked["period"] == "all"
            detail = await client.call("get_person", {"address": "a@x.com"}, timeout=5)
            assert len(detail["items"]) == 2 and "error" in await client.call("get_person", {"address": 5}, timeout=5)
            assert (await client.call("set_period", {"period": "bogus"}, timeout=5))["period"] == "all"
            with factory() as s:                                                # a new mail arrives: the change is pushed
                mail(s, 2, "a@x.com", EmailStatus.PROCESSED); s.commit()
            pushed = await asyncio.wait_for(seen.get(), 6)
            assert person(pushed, "a@x.com")["sent_to_agent"]["total"] == 2
            await client.disconnect()
        finally:
            await server.close()

    asyncio.run(scenario())
