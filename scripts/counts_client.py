r"""Print the live mail counts from the counts feed (a quick check that it works; no screen is needed).

  .\.venv\Scripts\python.exe scripts\counts_client.py [today|7d|30d|all] [an-address]

With an address it prints that person's counted mails (references and statuses) once and exits.
"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import socketio  # noqa: E402

from advantaalogix_agent.core.settings import get_settings  # noqa: E402


def table(snapshot: dict) -> str:
    rows = [f"Counts ({snapshot['period']})", f"{'person':44} {'sent to agent':>13} {'processed':>9} {'received from agent':>19}"]
    for p in snapshot["people"]:
        s, r = p["sent_to_agent"], p["received_from_agent"]
        rows.append(f"{p['address']:44} {s['total']:>13} {s['processed']:>9} {r['sent']:>19}")
    t = snapshot["totals"]
    rows.append(f"{'TOTAL (' + str(t['people']) + ' people)':44} {t['mails_sent_to_agent']:>13} {'':>9} {t['mails_received_from_agent']:>19}")
    rows.append(f"ignored from senders not on the list: {t['ignored_from_unlisted_senders']}")
    return "\n".join(rows)


async def main(argv) -> int:
    s = get_settings()
    period = next((a for a in argv if a in ("all", "today", "7d", "30d")), "all")
    address = next((a for a in argv if "@" in a), None)
    client = socketio.AsyncClient()

    @client.on("counts")
    async def _on_counts(snapshot):
        if address is None and snapshot["period"] == period:
            print(table(snapshot), flush=True)

    url = f"http://{s.counts_socket_host}:{s.counts_socket_port}"
    await client.connect(url, auth={"token": s.counts_socket_token.get_secret_value()})
    if address:
        detail = await client.call("get_person", {"address": address, "period": period})
        print(detail)
        await client.disconnect()
        return 0
    await client.call("set_period", {"period": period})
    print(table(await client.call("get_counts", {"period": period})), flush=True)
    await client.wait()
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(asyncio.run(main(sys.argv[1:])))
    except KeyboardInterrupt:
        pass
