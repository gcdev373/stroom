# Stat-pivot prototype

Prototype for [docs/prototype/vision/prototype-1.md](../../docs/prototype/vision/prototype-1.md): a world model
built from the event-logging schema, automated statistics and baselines, ranked findings, and (next) AI-led
triage with feedback that suppresses known-benign behaviour.

It is deliberately **outside Stroom** so the user experience can be explored quickly. Whatever we learn
(data contracts, pivot specs, interaction patterns) is meant to be folded into Stroom dashboards later.
Nothing here is wired into the Gradle build.

## Status

| Step | State |
|---|---|
| 0. Runtime configuration (no secrets in repo), LLM smoke check | done |
| 1. Entity map inferred from the event-logging JSON Schema + light curation | done |
| 2. Synthetic generator with planted stories | done |
| 3. Trawler: dense stats, baselines, peers, drift, new values, source health, ranked findings, feedback rules | done |
| 4. Pivot spec + compiler (validated against the entity map, parameterised read-only SQL) | done |
| 5. AI triage loop: FastAPI backend, read-only tools, LLM engine + offline mock engine, triage state store | done |
| 6. UI (React + Vite + Observable Plot): findings, triage, ghosted baseline, step cards, trail, decisions, rules | done |
| 6b. Incidents, categories, concern ordering, sparse contributions, automatic pivots, instant page with background assessment | done |
| 7. Evaluation and replay against the planted stories with the live model | next |
| 8. Write-up for Stroom dashboards | next |

## Quick start

```bash
cd prototype/stat-pivot
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m statpivot build          # entity map + 6 weeks of synthetic events + trawl (~10 s)
.venv/bin/python -m pytest -q                # 235 tests, ~10 min

(cd ui && npm ci && npm run build)            # builds ui/dist, served by the backend
.venv/bin/python -m statpivot serve           # http://127.0.0.1:8765 (loopback only by default)
.venv/bin/python scripts/demo_walkthrough.py  # scripted Reporting story against the running server
```

For UI development, run `npm run dev` in `ui/` (http://localhost:5173, proxies `/api` to the backend).

Without LLM settings the backend uses the **mock engine**: deterministic rules that follow the same contract as
the model. It is labelled "mock AI" in the UI. Supply the LLM settings at run time (below) to use the live model.

## Triage experience

1. **Overview**: a card per *category of concern* (security and misuse, service usage, operational change, data
   source health), each with its open and high-concern counts and its top incidents as plain-language headlines,
   such as "u0117 (Sales) did 28 exports on Document Store between 02:00-04:00 on Sat 14 Nov". Concern is a shared
   1-5 scale, so a quiet category is not pushed down by a noisy one. A banner shows feeds we cannot currently see.
2. **Incidents, not findings.** One real event produces many findings (the Reporting spike is a system, two hosts, a
   feed and a new object). They are grouped into one incident with a primary finding; when one user explains the
   activity, the story is about the user, not the system. Incidents are ordered by a deterministic **concern score**
   (how unusual, who is involved, when, how much the entity matters), so ordering never needs the model.
3. **The incident page is instant.** It shows the headline, who is involved (the contributors, their shares and
   departments, worked out by the statistics, with no pivot needed), the ghosted-baseline chart, and the **automatic
   pivots**: the obvious first steps (has this happened before, what else was the user doing, what was touched, what
   do peers do, what changed just before), chosen from the shape of the incident and run for you, each with a
   one-line takeaway.
4. **The assessment arrives afterwards, in the background.** The model is given the incident and the automatic
   pivots in one message, so it needs one call and no tool rounds. It explains what happened, lists explanations
   (routine, concerning, data quality) judged against that evidence, states caveats (for example "we cannot see"),
   and suggests steps that go *deeper* than the ones already run. The page shows progress meanwhile, and a model
   failure leaves everything else working. Assessments are cached per incident and data version.
5. **Investigate further** opens a session whose trail already contains the automatic steps. Steps are pivot specs:
   validated against the entity map and compiled to parameterised, read-only SQL (the model never writes SQL). You
   can build your own step from dropdowns or ask the assistant a question, and **Update from evidence** re-judges each
   explanation as supported, ruled out or open, linked to the steps that show it.
   **Your own step** has "Ask": the question and the assistant's answer appear beneath it (the question straight away,
   with a note that the model is working, then the answer, which also stays in the session). The assessment now has an
   `answer` field for this; without a model the mock engine says so and summarises what the evidence shows.
6. The **evidence trail** lists every step. Each view has its own URL, so back and forward walk the trail.
7. **Decision**: choose an outcome (each says what it tolerates and what still alerts), optionally "Suggest settings
   with AI" (it suggests the *settings*; it never writes the reason),
   edit, and save with a rationale in your own words (at least a short sentence, enforced by the server: only you know
   what the data cannot show, e.g. "this feed is always late on Mondays because the supplier has a meeting"). Saving
   the same decision twice records it once. Benign outcomes
   create a scoped known-behaviour rule (with a ceiling and an expiry), a baseline exclusion or a baseline reset.
   Escalation adds a watch annotation; data quality is recorded against the feed. Rules are append-only and
   versioned; revoking one needs a reason. Everything records the user. Changes apply on the next trawl.

### How the statistics get to "who did it" without a pivot

The dense, zero-filled series (feeds, systems, devices, users) say whether something that should be active has gone
quiet. Below that, zero-filling explodes (a system x action x user x object x day cube is about 379 million cells), so
the trawler also keeps a **sparse contribution table**: one row per non-zero (system, action, user, object, hour), about
266,000 rows for the default world. For every finding it derives the top contributors and their shares, the number of
distinct users, the **shape** (one actor, a few, broad), how unusual the hours are for that actor, which objects
nobody in their department has touched, and the nearest change record. Whatever the statistics cannot show directly
is answered by the automatic pivots.

### Security in this increment

* All model tools are read-only. Pivot specs are validated against an allow-list of dimensions, values are bound
  parameters, results are capped, and DuckDB external file access is switched off after loading.
* Event content and tool results reach the model inside delimited `<<DATA ...>>` blocks and are marked untrusted.
  The system prompt tells the model never to follow instructions found in them.
* The model only proposes. Decisions need a person, a rationale and an explicit click.
* Every model call (messages, tool calls, answers, token usage) is written to `audit/llm-YYYYMMDD.jsonl`
  (git-ignored). Keys never appear in logs, responses or the UI.
* The API sends CSP, `X-Frame-Options` and `nosniff` headers, and listens on loopback by default.
* **Deferred** (needed before real data): real authentication (OIDC via Stroom's identity provider) in place of the
  `X-Statpivot-User` header; authorisation (who may create global rules, who may see which findings); removing
  personal data before it goes into prompts; agreeing retention with whoever operates the proxy.

Outputs go to `data/` (git-ignored): `events.parquet`, `stats.parquet`, `findings.parquet`,
`source_health.parquet`, `peer_groups.parquet`, `new_values.parquet`, `entity-map.json`, `trawl-report.json`.

The ontology is read from the sibling `event-json/schema` checkout by default; set `STATPIVOT_SCHEMA_DIR` if it
lives elsewhere.

## Configuration (deploy/run time only)

The repository is public, so **no endpoint, key or certificate is ever committed**. Settings are resolved, highest
priority first, from:

1. environment variables (`LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL`, ...);
2. `<NAME>_FILE` variables naming a mounted secret file (e.g. `LLM_API_KEY_FILE=/run/secrets/llm_api_key`);
3. a YAML file named by `STATPIVOT_CONFIG`, kept outside version control (`config.local.yaml` is git-ignored);
4. built-in defaults, which contain no endpoint and no secret.

See [.env.example](.env.example) and [config.example.yaml](config.example.yaml) (placeholders only).

* **Organisation LiteLLM proxy / GPT-5.4**: set `LLM_BASE_URL`, `LLM_API_KEY` (or `_FILE`) and `LLM_MODEL` to the
  proxy's alias for the model. The OpenAI-compatible Chat Completions API is used, as Stroom's `OpenAIModelDoc` does.
* **Internal CA**: set `LLM_CA_BUNDLE` to a PEM file. Only that bundle is trusted for LLM calls; certificate and
  hostname verification cannot be turned off. Plain `http` is refused except for `localhost`.
* **Missing settings** mean mock AI mode, never a fallback to a public endpoint.
* `python -m statpivot config` prints the resolved settings with the key shown only as a fingerprint and the
  endpoint only as a host name.
* `python -m statpivot smoke-llm` checks the configured endpoint for everything the triage loop needs: chat,
  `reasoning_effort` pass-through, tool calls, a tool round trip, strict structured output and streaming. It sends
  only synthetic text.
* `scripts/check_no_secrets.sh` scans staged files (or `--all`) for keys, private keys, certificates and
  organisation hostnames. Run it before committing.

## What the trawler does

Everything is DuckDB SQL generated from the entity map, so a new dimension in the curation file gets statistics
without code changes.

* **Statistics**: counts and distinct counts (users, devices, objects) for every entity in `stat_entities` × action
  (plus all actions), by hour (for low-cardinality dimensions) and by day; median receipt delay per feed.
* **Dense series**: every series is zero-filled over every bucket, so a quiet source is a measurable zero.
* **Baselines**: median/MAD of the same hour-of-week (hourly) or the same day type (daily), with sigma floors so
  sparse counts do not produce absurd scores. Windows excluded by triage feedback are ignored when learning.
* **Peers**: entities sharing a peer attribute (user → department, device → site, system → environment).
* **Findings**: spikes (which must also beat the recent maximum and, for users, busy peers), drops (feeds, systems
  and devices only), latency, slow drift, and values never seen before, grouped per entity per day.
* **Source health**: hourly `silent` / `low` / `late` / `ok` per feed. Findings that depend on a degraded feed are
  labelled, so "nothing happened" can be told apart from "we cannot see".
* **Feedback rules**: applied after scoring, so the raw score is kept. A rule has a scope, a ceiling and an expiry;
  a finding above the ceiling resurfaces as `rule_exceeded`.

Default world (269k events, 2,400 users, 6 weeks): about 36k series and 1.75M dense points in about 3.5 s, and
about 45 findings over the 14-day evaluation window (about 3 per day). Every planted story is in the top 25.

## Planted stories (ground truth for evaluation)

Defined in `statpivot/world.py`, all in the final two weeks:

| Story | What the trawler should find |
|---|---|
| Reporting distinct users ~200 → ~1,800 after an unannounced configuration change at 07:40 | system spike (plus a new object, `Sales KPI`) |
| FEED-IDP silent for six hours | feed drop; dependent Identity findings marked degraded |
| u0117 slowly exporting more restricted Document Store folders | user drift |
| New `BulkAmendPayment` event type on Payroll | new value + Payroll Update spike |
| FEED-APPS receipt delay ~45 minutes for four hours | feed latency; overlapping findings marked degraded |
| u0117 exports 28 restricted folders between 02:10 and 03:40 on a Saturday | one-actor security incident: off-hours, objects no peer touches |
| wks-0412 scans ~600 ports on srv-fin-01 and sweeps 40 hosts; `svc-backup` then fails three logons from it and succeeds, elevates, runs `whoami`/`net`/`certutil`/encoded `powershell`/`sc`, installs a service and sends data to an outside address; the IDS alert reaches the log 23 minutes late | **one attack-chain incident** in kill-chain order, the top incident on the page |
| 203.0.113.77 tries two passwords against each of 25 accounts at 03:00; `u0233` then logs on from it, an address never used for them, and exports 12 folders | **a second chain**: spray then a success from a new source |
| HR Portal stops sending `Search` from Wednesday 14:00 while `View` and `Update` carry on | **event type gone quiet** (Data source health): the system and its feed look healthy |
| Payroll `Export` falls to a tenth of normal from Thursday while `View` and `Create` are normal | **event type far below normal** (Data source health) |
| Two applications appear for the first time: `Expenses` (four actions, hundreds of users) and `Badge Reader` (only `Authenticate`, one device) | listed under **New systems**; no findings, because there is no history to deviate from |

### Cyber-security incidents

A scan, a password spray and a failed-then-successful logon are statements about a *source* and how many distinct
things it touched, so they are invisible as a volume change on the system that logged them. `statpivot/netdetect.py`
therefore attributes to the source (`src_host` or `src_ip`) and uses distinct counts across a relationship:

* **fan-out**: distinct destination ports (scan) or hosts (sweep) per source per hour, against that source's own
  history, which is zero for almost every workstation;
* **spray**: distinct accounts failed per source address per hour;
* **compromise**: an account's success after a run of failures, or from an external address it has never used;
* **rare command**: a command never seen on that host before the evaluation window.

`statpivot/chain.py` then joins findings that share a host, address or account within a few hours into **one
incident**, orders its stages (reconnaissance, credential access, execution, exfiltration, detection), and writes the
story from the events: "wks-0412 scanned 602 ports on srv-fin-01, svc-backup then logged on from wks-0412 after 3
failed attempts and ran 5 commands never seen on that server." The firewall's volume spike is the *symptom* of the
scan and is folded into it rather than listed as a separate "feed volume rose" finding. The incident page shows the
sequence as five stages, and its automatic pivots ask what else the source touched, what the account did, what ran
on the target, and where the data went.

### Event-type health and new systems

A feed or a whole system going silent is caught by the feed and system series. The more dangerous case is a system that
keeps running while one kind of event disappears: nothing looks down, but anything that depends on those events is
blind. "No Search events" means *we cannot see searches*, not *nobody searched*.

`statpivot/healthdetect.py` reads the dense system x action series and raises, under **Data source health**:

* **event quiet**: at least 6 consecutive zero hours where the same-hour-of-week baseline expected at least 20 events;
* **event drop**: a day under a quarter of its baseline, for an event type that normally brings at least 15 a day.

Both are raised only when the rest of the system is still sending (at least half of normal hourly, 60% daily); if
everything went quiet it is a system or feed finding, and the drops it causes on the system, its hosts and its feed
are folded into the one event-type finding. The thresholds are deliberately blunt: a rare event type (about one a
day, like `Update`) can never be proved missing, and nights and weekends are judged against their own baseline, so
they raise nothing. The incident page lists what is missing, since when, what was expected, and what is still
arriving. Its automatic pivots ask what the system still sends, how long the type has been gone (judged against the
baseline day by day), whether every host stopped, and what changed just before.

**New systems** (`statpivot/newsystems.py`). A system first seen after the learning period and within the last 28 days
has no history, so its first day is a "spike", its event types are "new", and it distorts the baselines of the feed
and hosts it shares. Until an analyst declares it live its events are held out of the statistics (the `events` view
the trawler reads excludes them; `events_all` is the unfiltered source used for the profile). It is profiled instead:
what it sends, volume per day, users, devices, feeds, event and object types, a sample, and plain notes ("only one
kind of action", "6 days of history: not enough for a baseline"). Security sources (identity, firewall, EDR, OS audit)
are listed but never held back, because their few events are the evidence in attack chains.

**Mark live** creates a `system_live` rule (a rationale is required; it is versioned and can be revoked; it does not
expire). The system's statistics start at the date given, so the ramp-up before it is not mistaken for an anomaly, and
from then on a missing or new event type becomes a Data source health incident. Optionally the analyst records the
event types it should send. Like every rule it applies at the next re-trawl (**Re-trawl now**); revoking it returns
the system to the New systems list.

### Declaring a "new normal", closing the incident, and the entity graph

**What a new normal is about.** "Host" is ambiguous (a person's own machine, the server that logged the event, a host
that was reached), so the system works it out from the events rather than from the finding's entity. For an incident
it lists every scope that explains at least 60% of the activity (`statpivot/newnormal.py`): the user, the user's
machine, *this user on this machine*, the department, the server, the application. Each has its share, how many other
users share it, and a plain explanation ("only one person in the department did this, so a department rule would be
broader than the evidence supports"). The assistant (`statpivot/scopeadvice.py`) may only choose among these
candidates, ask the analyst a question when the evidence cannot settle it (a rota or a one-off? the person or the
machine?); anything else it returns is discarded for the rule-based advice, so it cannot invent a scope. The mock
engine gives the same advice without a model. The options are shown as soon as the decision panel opens (no "Draft
with AI" needed): `GET .../new-normal?quick=true` answers at once with the rule-based recommendation and the page then
asks again for the model's, which replaces it unless the analyst has already chosen. Every option says what it
**tolerates** ("the user svc-backup on the user's machine 10.250.0.10 doing up to 17 events a day, Mon-Fri 08:00-17:59")
and what **still alerts**. The sentences are built on the server (`statpivot/words.py`), in one grammar: activity is
*by* someone, *from* a machine and *against* an application, never something an application "does", and a dimension left
open is said to be open: "up to 6 searches a day **by** u0018, **from any machine**, **against** HR Portal, on
Wednesdays, 07:00-15:59; still alerts: anything more than that, and the same activity by anyone else or against any
other application". The same grammar describes stored rules (the Rules page, the Closed view, the graph's hover).

**One set of tick boxes, one list of outcomes.** The decision panel has a single group of tick boxes (the user, their
machine, the department, the server, the application; for a feed, the feed and the endpoint the lateness is confined
to) and a single list of six outcomes, one radio each: *the new normal*, *expected behaviour*, *a one-off*, *data
quality*, *escalate* and *not sure*. The assistant's recommended combination is ticked to start with and the "Shortcuts"
under the boxes tick the other sensible ones. Whatever is ticked drives the wording of **all three benign outcomes**
(`POST .../new-normal/evaluate` returns an `outcomes` entry for each, in the one grammar), and the level, days, hours
and four-week preview follow it too; typing your own level, days or hours keeps them. Untick the application and the
sentences say "against any application". A scope can name any combination of dimensions.

* **The new normal** and **expected behaviour** are both a scoped, capped, expiring rule (`new_normal`); expected
  behaviour is marked `basis: "expected"` so the Rules page says which it is. The old entity-only known-behaviour rule is
  still understood (and still used if no boxes are ticked through the API) but the panel no longer creates it.
* **A one-off** is a `baseline_exclusion` for the day. Baselines are kept for users, applications, servers and feeds, so
  it is filed under the first of those ticked and leaves the day out of each of them; a machine or a department alone
  has no baseline and is refused with the reason.
* **Activity that stopped** (nothing behind the finding) cannot be a new normal or expected behaviour, since there is
  nothing to tolerate; it can still be a one-off, and it still offers its own entity to tick.
* **Escalate** puts a watch note on **every ticked entity** (tick the user and the application and both get one),
  each with the analyst's reason and a link to the incident; with nothing ticked it watches the finding's own entity.
  A note shows on the entity's page and in the graph (an amber dashed ring, listed in the hover and the side panel) and
  is given to the assistant as context. It does **not** raise concern or alert by itself, and the sentence says so.
* **Data quality** is recorded against the ticked feed (or, with none ticked, the one named in the text box, which
  starts as the finding's own feed); it needs a feed one way or the other.
* **Not sure** records nothing and keeps the incident open. None of the three needs a scope.

**Days and hours.** The level, days and hours a benign rule records are shown as soon as the panel opens (before an
outcome is chosen) and edited there: tick the days ("working days" / "every day" shortcuts, none ticked = every day) and
set the hours from-to or "any hour". The default is the working days and hours (`working_hours` in the curation file,
Mon-Fri 08:00-17:59) wherever the activity happened in them, for applications and servers as well as people; otherwise
the observed hours for people's behaviour and any time for a server or application.

**The button says what it is waiting for.** "Record decision" is never silently disabled: beside it is the one thing
missing (choose what to record, tick at least one thing, name the feed, say why in your own words with a count of the
characters still needed). Nothing is recorded until all of it is satisfied; the server insists on the same.

**A late or quiet feed is the feed's baseline** (`statpivot/feednormal.py`). For a finding about a feed's receipt delay
or volume the candidates are the feed itself or, when the late events come from one server or machine while the feed
also carries on-time events from elsewhere, that endpoint; never the user and their machine. The declared level is a
*delay* in seconds (longest seen plus 20%) or a volume *floor* (lowest seen less 20%), and the default window is the
weekdays and hours the feed has actually been this way ("late on Mondays" becomes a Monday window). A later arrival
still alerts. The rule records `level_kind` so a feed rule never suppresses a per-day count and the reverse.

**Defaults.** The declared level is the busiest day observed plus 20%, in events per day; it is required, so a new
normal is never an open-ended blind spot and anything above it still alerts (`rule_exceeded`). The window is *working
hours* (`working_hours` in the curation file, weekdays 08:00-17:59) for behaviour that people initiate and that
happened in working hours; if it happened outside them the observed hours are proposed and the analyst is asked about
it; servers and applications default to any time. Benign "known behaviour" rules drafted for a user get the same
default. A preview shows what the rule would have covered over the previous four weeks, and on how many days it
would have been exceeded.

**Entity views** (`#/entities`, `#/entity/<kind>:<name>`; `statpivot/entityview.py`). The list shows every user,
machine, application, feed, server and department ordered by how many open findings relate to it (then highest concern),
with tabs per kind, a name search and an "include those with nothing open" switch. An entity's page shows what is open
about it, then the history (what was closed, by whom, why, and which rule) below. A finding is related to an entity in
one of three ways, and the page says which and why:

* **about it**: the finding's own subject is the entity;
* **in an incident that involves it**: the finding sits in an incident whose centres include the entity (the machines and
  accounts of an attack chain, the user and application of a spike), whatever the finding's own subject is;
* **context**: it merely touches the entity (its feed was silent or late when the finding happened, or another finding
  sits on an application the entity's incident touches). Context is shown dimmed in a collapsed section, is never counted
  as "open" for the entity and never pre-selected for anything.

Being *related* is deliberately not the same as being *grouped*: seeing a finding for context does not pull it into the
incident. The incident page lists what it involves ("Involves: ...") and each is a way in to the entity's page; so do the
graph's side panel ("Its findings") and the rule page.

**Grouping findings into one incident.** Every finding on an entity page has a tick box (so does each incident, to tick
its findings at once; context findings are ticked one at a time). "Group as one incident" treats whatever is ticked as a
single incident, with an optional name, and takes you to its page. Grouping records no decision and closes nothing.

* **It is exact.** An analyst's group takes in nothing else and its members join nothing else, however the automatic
  rules would have grouped them. A group of one finding keeps that finding out of the incident it would have joined.
* **It survives a re-trawl.** Groups are kept by finding id (finding ids are stable; automatic incident ids are hashes of
  their members and are not). A group keeps its own id (`g...`), so links to it stay good. A member that has gone just
  drops out, and the incident page says "N of the M findings grouped are still findings".
* **A finding is in at most one group.** Grouping a finding again moves it, and a group left with none is removed; the
  action bar says so first ("3 of these are already in the group 'X', which keeps its other 2").
* **The name.** Defaults to the system's own headline; type your own ("Attack on wks-0412"). It can be changed later from
  the incident page without a re-trawl, and the system's own headline is shown there for reference.
* **Ungroup** (on the incident page) puts the findings back to being grouped automatically. Nothing is closed or lost.
* **Closed findings cannot be grouped**, because a closure belongs to the incident it closed; revoke the rule first.
* API: `POST /api/groups`, `PATCH /api/groups/{id}` (rename), `DELETE /api/groups/{id}`. Grouping re-runs the trawl
  (a few seconds), as it changes how incidents are built.

**Dealing with a selection together, leaving the rest open.** "Deal with these N together…" (next to "Group as one
incident") opens `#/together/<kind>:<name>` for exactly the ticked findings (`POST /api/selections`). It lists them and
says in words what it leaves open ("2 findings of <incident> stay open, to deal with separately"), then shows the same
decision panel as for a single finding. Grouping and dealing with them are independent: group without deciding, decide
without grouping, or both.

* **The decision is over the combined activity.** The tick boxes, the new-normal candidates, the default level and the
  four-week preview are all worked out from the *union* of the findings' events (an event behind two findings is counted
  once). Anything the findings do not share (their action, measure or kind) is left open in the rule rather than limited to
  one finding's. The preview counts what the level counts (a level in "updates a day" is checked against updates, not
  against everything the scope did).
* **It closes exactly what was ticked.** One decision, one reason, one closure recording those finding ids. What was not
  ticked stays open as its own incident, with the rest of that incident's findings intact; the closed ones become history
  on the entity page and in the Closed view.
* **The incident says so.** An incident with some findings closed shows "8 of 10 findings are closed by earlier
  decisions; the other 2 are still open" (`closed_count` / `closed_finding_ids`). Closing the remainder later closes only
  what is still open, so closures never overlap.
* **Escalate and data quality** over a selection behave as for one finding: a watch note on each ticked entity, a
  source-quality note on the ticked feed; neither closes anything.
* A closed finding cannot be selected (revoke the rule that closed it first).

**An incident is its core plus earlier activity** (`statpivot/background.py`). The grouping rule "the same person doing
the same kind of thing, however far apart" is useful (u0117's overnight bulk export is far more worrying beside the seven
earlier hours in which they exported things nobody had exported before) but it used to make the incident's time range and
headline disagree. Now an incident is still one incident, in two parts:

* the **core** is the event itself: the primary finding and everything within the grouping gap of it. The headline, the time
  range and the finding count describe the core;
* the **earlier activity** is what joined only through the same-person rule, further away. It is gathered into **activity
  groups** of the same kind of thing ("u0117 has a history of exporting things nobody has exported before: 7 findings, 2 to
  11 Nov"), shown on the incident page and, indented beneath the incident, on the entity page, newest first.

Each group has **one tick that adds it to the incident**. Unticked (the default), a decision on the incident closes the
core only and the history stays open and visible. Ticked, the decision covers the core and the group together, worked out
from their combined activity (the same machinery as dealing with a selection), and unticking takes it back. Which findings
are *in* the incident does not change, so incident ids and closures are untouched; what is ticked is kept by finding id, so
it survives a re-trawl. API: `POST /api/incidents/{id}/background` `{group, include}`. On the entity page an incident's own
findings sit at the margin, the rest of the event is indented under "Also part of this incident", each line starts with its
date, and the reason a finding is shown is said once per group (or only for context) rather than on every line.

**Known behaviours have pages.** Every rule is a page (`#/rules/<id>`, `GET /api/rules/{id}`) with its summary in words,
the analyst's reason, what it is about (linked to the graph), the incident it was recorded from and its history. The
Rules table, the Closed view and the graph all link to it. Resting the pointer on a node with a green dashed ring lists
its rules with their reasons and a link to each; the side panel lists the same.

**Closing.** A benign decision closes the *whole incident* at once. The closure is held against the incident's
findings (an incident id is a hash of its members and changes when a re-trawl groups them differently), and records
who, why and exactly what was declared. It stops holding if the rule is revoked or expires, or if a finding exceeds the
declared level. Browse them under **Closed**. A new normal no longer wipes the entity's baseline (the old
`baseline_reset`, still supported for existing rules, did, which blinded the entity for weeks); it is a scoped rule the
trawler applies from the sparse contributions, so "this user on this machine" needs no dense series.

**Graph.** `statpivot/relations.py` builds `relationships` and `entities` from the contributions: people to the
applications they use, their machines, their department, applications to servers and feeds, machines to machines,
and logons from a machine to an account, each with events, days active and first/last seen. A new connection (first
seen in the evaluation window) is drawn dashed red: a first-ever logon from a machine stands out. A whole-estate graph
of 2,400 users would be unreadable, so `statpivot/graph.py` never returns one: the **estate** view is departments,
applications, feeds, servers and sites (about 40 nodes); a **neighbourhood** grows by relevance (an edge is kept only if
it is among its end's strongest, a large share of its activity, or new), a *hub* is shown but not expanded through, the
kinds are interleaved so the few important neighbours are not crowded out by thousands of users, many similar leaves
fold into "2,261 users", and the total is capped at 60 (150 at most). What was left out is reported. Open from an
incident ("See who and what is connected"), from a search, or by clicking a node. Findings still say `host` and
`address`; the graph maps them onto its own kinds (`FINDING_KIND`) rather than renaming them.

## Resetting the system

`python -m statpivot reset` puts the system back to a known state and asks before deciding anything. It shows what is
there now (decisions, rules, closures, notes, groupings, trails; the size of the data and the model audit log), then asks:

* what to do with **what analysts recorded**: keep it, forget only the evidence trails, or delete everything (decisions,
  rules, closures, notes, groupings). Deleting needs you to type `reset`; `--yes` cannot supply that. A dated backup of the
  state database (`state-backup-YYYYMMDD-HHMMSS.sqlite`, next to it) is kept unless you say not to;
* whether to **regenerate the synthetic events** (a new world: every finding id changes, so a kept record would refer to
  findings that no longer exist; the script says so);
* whether to **delete the model audit log**, only if there is one;

and always **re-trawls afterwards** (`--no-retrawl` to skip, with a warning), because decisions, rules and groupings are
applied while the trawl builds `data/`: deleting the state without re-trawling leaves incidents grouped by groups that no
longer exist. It warns if something is listening on the app's port (the state file is open while it runs).

Everything it asks can be given as a flag, so it can be scripted: `--state keep|trails|clear`, `--[no-]regenerate`,
`--[no-]audit`, `--seed N`, `--no-backup`, `--no-retrawl`, `--yes` (take the default of every question), `--dry-run` (say
what would happen and do nothing). "Re-trawl now" in the app and the script share one function (`statpivot/retrawl.py`), so
they cannot disagree about what a trawl takes in.

## Loading the same data into Stroom

`python -m statpivot export-events --out events.jsonl` writes one event-logging JSON `Event` per line, in the shape
the `event-json` XSLT (`json-to-event-logging.xsl`) converts to event-logging XML.
