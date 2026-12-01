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
| 7. Evaluation and replay against the planted stories with the live model | next |
| 8. Write-up for Stroom dashboards | next |

## Quick start

```bash
cd prototype/stat-pivot
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m statpivot build          # entity map + 6 weeks of synthetic events + trawl (~10 s)
.venv/bin/python -m pytest -q                # 48 tests, ~50 s

(cd ui && npm ci && npm run build)            # builds ui/dist, served by the backend
.venv/bin/python -m statpivot serve           # http://127.0.0.1:8765 (loopback only by default)
.venv/bin/python scripts/demo_walkthrough.py  # scripted Reporting story against the running server
```

For UI development, run `npm run dev` in `ui/` (http://localhost:5173, proxies `/api` to the backend).

Without LLM settings the backend uses the **mock engine**: deterministic rules that follow the same contract as
the model. It is labelled "mock AI" in the UI. Supply the LLM settings at run time (below) to use the live model.

## Triage experience

1. **Findings**: a ranked list with source-health badges, a "show suppressed" toggle and a "Re-trawl now" button
   that applies the current rules.
2. **Opening a finding** starts a session. The chart shows the actual series over the ghosted learned-normal band,
   with the expected line, the peer median and out-of-band points marked. The assistant gives a first assessment:
   what happened, how significant it is, possible explanations (routine, concerning, data quality), caveats (for
   example "we cannot see" when a feed was degraded) and 3-5 **suggested next steps** chosen for this finding.
3. **Suggested steps are pivot specs**: structured, validated against the entity map and compiled into
   parameterised, read-only SQL. The model never writes SQL. Proposed steps are run in the background, so clicking
   a card is instant.
4. **Your own step** builds the same spec from dropdowns, so you can pivot on anything. You can also **ask** the
   assistant a question in plain language.
5. **"Update from evidence"** re-assesses: each explanation is marked supported, ruled out or open, with links to
   the steps that show it.
6. The **evidence trail** lists every step. Each view has its own URL, so the browser's back and forward buttons
   walk the trail and any view can be shared.
7. **Decision**: choose an outcome, optionally "Draft with AI", edit, and save with a rationale. Benign outcomes
   create a scoped known-behaviour rule (with a ceiling and an expiry), a baseline exclusion or a baseline reset.
   Escalation adds a watch annotation; data quality is recorded against the feed. Rules are append-only and
   versioned; revoking one needs a reason. Everything records the user. Changes apply on the next trawl.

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

## Loading the same data into Stroom

`python -m statpivot export-events --out events.jsonl` writes one event-logging JSON `Event` per line, in the shape
the `event-json` XSLT (`json-to-event-logging.xsl`) converts to event-logging XML.
