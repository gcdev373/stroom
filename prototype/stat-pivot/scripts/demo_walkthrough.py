"""Scripted walkthrough of the Reporting story against a running server (python -m statpivot serve).

Prints what the analyst would see at each stage and how long each call took. Useful as a smoke test after deploy
and as a demo script. Usage: python scripts/demo_walkthrough.py [base_url]
"""

import json
import sys
import time
import urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8765"
USER = "demo-analyst"


def call(method: str, path: str, body=None):
    request = urllib.request.Request(BASE + path, method=method,
                                     data=None if body is None else json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json", "X-Statpivot-User": USER})
    started = time.monotonic()
    with urllib.request.urlopen(request, timeout=120) as response:
        data = json.loads(response.read())
    return data, round((time.monotonic() - started) * 1000)


def main() -> None:
    findings, ms = call("GET", "/api/findings")
    print(f"{len(findings)} findings ({ms} ms). Top 5:")
    for f in findings[:5]:
        print(f"  {f['rank']:>2} {f['kind']:<9} {f['entity_dim']}={f['entity']} {f['action']} {f['measure']} "
              f"{f['value']:.0f} vs {f['expected'] or 0:.0f}  [{f['source_health']}]")
    finding = next(f for f in findings if f["entity"] == "Reporting" and f["measure"] == "distinct_user")

    view, ms = call("POST", "/api/sessions", {"finding_id": finding["finding_id"]})
    a = view["assessment"]
    print(f"\nOpened session ({ms} ms, engine={view['engine']}): {a['headline']}")
    for hyp in a["hypotheses"]:
        print(f"  [{hyp['status']}] {hyp['statement']}")
    print("  Suggested steps: " + " | ".join(step["spec"]["title"] for step in a["steps"]))

    step = next(s for s in a["steps"] if s["spec"]["title"] == "What changed just before?")
    result, ms = call("POST", f"/api/sessions/{view['session_id']}/steps", {"spec": step["spec"], "proposed": True})
    print(f"\nRan '{step['spec']['title']}' ({ms} ms, prefetched={result['prefetched']}): {result['description']}")
    for row in result["rows"][:5]:
        print(f"  {row}")

    who = next(s for s in a["steps"] if s["spec"]["title"] == "Who else does this?")
    result, ms = call("POST", f"/api/sessions/{view['session_id']}/steps", {"spec": who["spec"], "proposed": True})
    print(f"\nRan '{who['spec']['title']}' ({ms} ms): {result['row_count']} departments")

    view, ms = call("POST", f"/api/sessions/{view['session_id']}/ask", {})
    print(f"\nUpdated assessment ({ms} ms):")
    for hyp in view["assessment"]["hypotheses"]:
        print(f"  [{hyp['status']}] {hyp['statement']} {hyp['evidence']}")

    draft, ms = call("POST", f"/api/sessions/{view['session_id']}/draft", {"decision": "benign_one_off"})
    print(f"\nDraft decision ({ms} ms): {draft['draft']['decision']} - {draft['draft']['rationale']}")


if __name__ == "__main__":
    main()
