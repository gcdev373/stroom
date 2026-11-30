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
| 4. Pivot spec + compiler | next |
| 5. AI triage loop (FastAPI) | next |
| 6. UI (React + Vite + Observable Plot) | next |
| 7. Evaluation and replay | next |

## Quick start

```bash
cd prototype/stat-pivot
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m statpivot build          # entity map + 6 weeks of synthetic events + trawl (~10 s)
.venv/bin/python -m pytest -q                # 31 tests, ~20 s
```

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
