"""Command line entry point: ``python -m statpivot <command>``.

Commands:
  config        Show the resolved configuration (never prints secrets).
  entity-map    Derive the entity map from the event-logging JSON Schema and the curation file.
  generate      Generate the synthetic world into the data directory.
  trawl         Compute statistics, baselines, source health and ranked findings.
  build         entity-map + generate + trawl.
  reset         Put the system back to a known state (asks before anything irreversible; --dry-run to see).
  export-events Write generated events as event-logging JSON (one Event per line) for loading into Stroom.
  smoke-llm     Day-0 check of the configured LLM endpoint (tool calls, structured output, streaming ...).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from statpivot.config import PROTOTYPE_ROOT, ConfigError, load_config

CURATION = PROTOTYPE_ROOT / "curation" / "entity-curation.yaml"


def _entity_map(config):
    from statpivot.ontology import load_entity_map

    return load_entity_map(config.schema_dir, CURATION)


def cmd_config(config, _args) -> int:
    print(json.dumps(config.describe(), indent=2))
    return 0


def cmd_entity_map(config, _args) -> int:
    entity_map = _entity_map(config)
    config.data_dir.mkdir(parents=True, exist_ok=True)
    path = config.data_dir / "entity-map.json"
    path.write_text(json.dumps(entity_map.to_dict(), indent=2), encoding="utf-8")
    print(json.dumps(entity_map.curation_report, indent=2))
    print(f"wrote {path}")
    return 0


def cmd_generate(config, args) -> int:
    from statpivot.generate import generate

    summary = generate(config.data_dir, seed=args.seed, users=args.users, weeks=args.weeks)
    print(json.dumps(summary, indent=2))
    return 0


def cmd_trawl(config, _args) -> int:
    from statpivot.trawl import Trawler

    events = config.data_dir / "events.parquet"
    if not events.is_file():
        print(f"No events at {events}; run `python -m statpivot generate` first.", file=sys.stderr)
        return 2
    result = Trawler(_entity_map(config)).run(events, config.data_dir)
    print(json.dumps(result.report, indent=2, default=str))
    return 0


def cmd_build(config, args) -> int:
    for step in (cmd_entity_map, cmd_generate, cmd_trawl):
        code = step(config, args)
        if code:
            return code
    return 0


def cmd_export_events(config, args) -> int:
    from statpivot.generate import iter_event_logging

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with out.open("w", encoding="utf-8") as handle:
        for event in iter_event_logging(config.data_dir / "events.parquet", limit=args.limit):
            handle.write(json.dumps(event) + "\n")
            count += 1
    print(f"wrote {count} events to {out}")
    return 0


def cmd_smoke_llm(config, _args) -> int:
    from statpivot.llm import run_smoke_checks

    print(json.dumps(config.llm.describe(), indent=2))
    if not config.llm.enabled:
        print("LLM not configured (mock mode). Supply LLM_BASE_URL, LLM_API_KEY[_FILE] and LLM_MODEL at run "
              "time - see .env.example.", file=sys.stderr)
        return 2
    results = run_smoke_checks(config.llm)
    for result in results:
        mark = "PASS" if result.ok else "FAIL"
        extra = f" {json.dumps(result.data)}" if result.data else ""
        print(f"{mark:4} {result.name:26} {result.seconds:6.2f}s  {result.detail}{extra}")
    return 0 if all(result.ok for result in results) else 1


def cmd_reset(config, args) -> int:
    from statpivot import reset

    return reset.run(config, args)


def cmd_serve(config, args) -> int:
    import uvicorn

    from statpivot.api import create_app

    print(json.dumps(config.describe(), indent=2))
    uvicorn.run(create_app(config), host=args.host, port=args.port, log_level="info")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="statpivot", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("config")
    sub.add_parser("entity-map")
    for name in ("generate", "build"):
        command = sub.add_parser(name)
        command.add_argument("--seed", type=int, default=7)
        command.add_argument("--users", type=int, default=2400)
        command.add_argument("--weeks", type=int, default=6)
    sub.add_parser("trawl")
    export = sub.add_parser("export-events")
    export.add_argument("--out", required=True)
    export.add_argument("--limit", type=int)
    sub.add_parser("smoke-llm")
    from statpivot import reset as reset_command

    reset_command.add_arguments(sub.add_parser("reset", help="reset the state database and/or the data, with questions"))
    serve = sub.add_parser("serve")
    # Loopback by default: exposing it needs a deliberate choice (and real authentication in front of it).
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8765)
    args = parser.parse_args(argv)

    try:
        config = load_config()
    except ConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2
    handlers = {
        "config": cmd_config, "entity-map": cmd_entity_map, "generate": cmd_generate, "trawl": cmd_trawl,
        "build": cmd_build, "export-events": cmd_export_events, "smoke-llm": cmd_smoke_llm, "serve": cmd_serve,
        "reset": cmd_reset,
    }
    return handlers[args.command](config, args)


if __name__ == "__main__":
    sys.exit(main())
