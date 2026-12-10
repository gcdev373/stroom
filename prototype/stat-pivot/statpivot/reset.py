"""``python -m statpivot reset``: put the system back to a known state, asking before anything irreversible.

What can be reset, from least to most drastic:

* the **analysts' record** (the state database): decisions, rules, closures, notes, groupings, evidence trails;
* the **trawl output** (``data/``'s statistics, findings and incidents), which is recomputed from the events and the record;
* the **model audit log** (``audit/``): what was sent to the model;
* the **events themselves**: regenerated synthetic data (a different world, so every finding id changes).

The things that are easy to get wrong are said out loud: deleting the record without re-trawling leaves incidents grouped by
groups that no longer exist, so the script always re-trawls after a reset of the record (and says so). It never deletes
anything without a typed confirmation, and it keeps a dated backup of the state database unless told not to.

Everything it needs to ask is a question with a default and an explanation; with ``--yes`` the defaults are taken, and with
explicit flags nothing is asked. ``--dry-run`` says what would happen and does nothing.
"""

from __future__ import annotations

import argparse
import shutil
import sqlite3
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable

from statpivot.config import AppConfig

COUNTS = (("decisions", "decisions"), ("rules", "rules (all versions)"), ("closures", "closures"),
          ("annotations", "notes (watch / source quality)"), ("incident_groups", "analyst groupings"),
          ("sessions", "evidence trails (sessions)"))
TRAWL_FILES = ("stats", "findings", "source_health", "peer_groups", "new_values", "new_systems", "incidents",
               "finding_incident", "contrib", "relationships", "entities")


@dataclass
class Plan:
    """What the reset will do, decided by flags and answers."""
    state: str = "keep"                   # keep | clear (everything) | trails (sessions only) | no-rules (record, keep rules)
    backup: bool = True
    audit: bool = False
    regenerate: bool = False
    seed: int = 7
    retrawl: bool = True
    notes: list[str] = field(default_factory=list)


def summarise_state(path: Path) -> dict[str, int] | None:
    """How much the analysts have recorded, or None if there is no database."""
    if not path.is_file():
        return None
    out: dict[str, int] = {}
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        for table, _ in COUNTS:
            try:
                out[table] = con.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
            except sqlite3.OperationalError:
                out[table] = 0
        try:
            out["active_rules"] = con.execute(
                "SELECT count(*) FROM rules r JOIN (SELECT rule_id, max(version) v FROM rules GROUP BY rule_id) m "
                "ON r.rule_id = m.rule_id AND r.version = m.v WHERE r.status = 'active'").fetchone()[0]
        except sqlite3.OperationalError:
            out["active_rules"] = 0
    finally:
        con.close()
    return out


def size_of(path: Path) -> int:
    if path.is_file():
        return path.stat().st_size
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file()) if path.is_dir() else 0


def human(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n} B"


def describe(config: AppConfig, counts: dict[str, int] | None) -> list[str]:
    lines = [f"State database : {config.state_db}"]
    if counts is None:
        lines.append("                 (none yet)")
    else:
        lines.append("                 " + ", ".join(f"{counts[t]} {label}" for t, label in COUNTS if counts[t]) or "empty")
        if not any(counts[t] for t, _ in COUNTS):
            lines[-1] = "                 empty"
    lines += [f"Trawl output   : {config.data_dir}  ({human(size_of(config.data_dir))}, includes the events)",
              f"Model audit log: {config.audit_dir}  ({human(size_of(config.audit_dir))})"]
    return lines


class Asker:
    """Questions with explanations and defaults. ``ask`` and ``say`` are injected so tests can drive it."""

    def __init__(self, ask: Callable[[str], str] = input, say: Callable[[str], None] = print, assume_yes: bool = False):
        self._ask, self.say, self.assume_yes = ask, say, assume_yes

    def choose(self, question: str, options: list[tuple[str, str]], default: str, why: str = "") -> str:
        """Pick one of ``options`` ([(key, what it does)]). Enter takes the default; ``--yes`` always does."""
        if self.assume_yes:
            self.say(f"{question} -> {default} (default)")
            return default
        self.say("")
        self.say(question)
        if why:
            self.say(f"  {why}")
        for key, text in options:
            self.say(f"  [{key}]{' (default)' if key == default else ''} {text}")
        keys = {k for k, _ in options}
        while True:
            answer = self._ask(f"  choose {'/'.join(k for k, _ in options)} [{default}]: ").strip().lower() or default
            if answer in keys:
                return answer
            self.say(f"  Please answer one of: {', '.join(sorted(keys))}.")

    def yes(self, question: str, default: bool, why: str = "") -> bool:
        return self.choose(question, [("y", "yes"), ("n", "no")], "y" if default else "n", why) == "y"

    def confirm_word(self, word: str, what: str) -> bool:
        """Irreversible: the user must type ``word``. Never taken by default, not even with ``--yes``."""
        self.say("")
        self.say(what)
        return self._ask(f"  type '{word}' to go ahead, anything else cancels: ").strip() == word


def decide(config: AppConfig, counts: dict[str, int] | None, args: argparse.Namespace, asker: Asker) -> Plan:
    """Turn flags and answers into a plan. Questions are asked only where there is something to decide."""
    plan = Plan(seed=args.seed, backup=not args.no_backup)
    recorded = counts is not None and any(counts[t] for t, _ in COUNTS)

    # ---- the analysts' record
    if args.state is not None:
        plan.state = args.state
    elif not recorded:
        plan.notes.append("The state database is empty or absent: nothing to reset there.")
    else:
        plan.state = asker.choose(
            "What should happen to what analysts have recorded?",
            [("keep", "keep it all (decisions, rules, closures, notes, groupings)"),
             ("trails", "keep decisions and rules, but forget evidence trails (the steps run in each session)"),
             ("clear", "delete everything recorded: start with no decisions, rules, closures, notes or groupings")],
            "keep", f"There are {counts['active_rules']} active rule(s), {counts['closures']} closure(s), "
                    f"{counts['annotations']} note(s) and {counts['incident_groups']} grouping(s).")
    if plan.state == "clear" and recorded and args.state is None and not args.yes:
        if not asker.yes("Keep a dated backup of the state database first?", plan.backup,
                         "A backup is a copy next to it, so a mistaken reset can be undone by copying it back."):
            plan.backup = False

    # ---- the events
    if args.regenerate is not None:
        plan.regenerate = args.regenerate
    else:
        plan.regenerate = asker.yes(
            "Also regenerate the synthetic events (a new world)?", False,
            "No keeps the events you have and only recomputes findings and incidents. Yes replaces the events, so every "
            "finding id changes and anything recorded against the old ones no longer matches.")
    if plan.regenerate and plan.state != "clear" and recorded:
        plan.notes.append("The events are being regenerated but the record is kept: decisions will refer to findings "
                          "that may no longer exist. Consider clearing the record too.")

    # ---- the audit log
    if args.audit is not None:
        plan.audit = args.audit
    elif size_of(config.audit_dir):
        plan.audit = asker.yes("Delete the model audit log?", False,
                               "It records what was sent to the model and what came back. The app does not need it.")

    plan.retrawl = not args.no_retrawl
    if not plan.retrawl and (plan.state in ("clear", "trails") or plan.regenerate):
        plan.notes.append("You chose not to re-trawl: incidents on screen will still reflect the old record until you "
                          "press 'Re-trawl now' or run `python -m statpivot trawl`.")
    return plan


def show(plan: Plan, config: AppConfig, say: Callable[[str], None] = print) -> None:
    say("")
    say("This will:")
    steps = {"keep": "keep the state database as it is",
             "trails": "forget evidence trails (sessions); keep decisions, rules, closures, notes and groupings",
             "clear": "DELETE the state database: every decision, rule, closure, note, grouping and trail"}
    say(f"  - {steps[plan.state]}")
    if plan.state in ("clear", "trails") and plan.backup and config.state_db.is_file():
        say("  - first copy it to a dated backup next to it")
    say("  - " + (f"regenerate the synthetic events (new seed {plan.seed})" if plan.regenerate
                  else "keep the events you have"))
    say("  - " + ("delete the model audit log" if plan.audit else "keep the model audit log"))
    say("  - " + ("then re-trawl, so incidents match the new state" if plan.retrawl
                  else "NOT re-trawl (incidents on screen will be out of date)"))
    for note in plan.notes:
        say(f"  ! {note}")



def apply(plan: Plan, config: AppConfig, say: Callable[[str], None] = print,
          trawl: Callable[[AppConfig], dict] | None = None,
          generate: Callable[[AppConfig, int], dict] | None = None) -> list[str]:
    """Do it. Returns what was done. ``trawl`` and ``generate`` are injectable for tests."""
    done: list[str] = []
    db = config.state_db
    if plan.state in ("clear", "trails") and db.is_file():
        if plan.backup:
            backup = db.with_name(f"{db.stem}-backup-{datetime.now():%Y%m%d-%H%M%S}{db.suffix}")
            shutil.copy2(db, backup)
            done.append(f"backed up the state database to {backup}")
            say(done[-1])
        if plan.state == "clear":
            for path in (db, db.with_name(db.name + "-wal"), db.with_name(db.name + "-shm")):
                path.unlink(missing_ok=True)
            done.append("deleted the state database")
        else:
            con = sqlite3.connect(db)
            con.execute("DELETE FROM sessions")
            con.commit()
            con.close()
            done.append("forgot evidence trails")
        say(done[-1])
    if plan.audit and config.audit_dir.is_dir():
        shutil.rmtree(config.audit_dir)
        done.append("deleted the model audit log")
        say(done[-1])
    if plan.regenerate:
        say("regenerating the synthetic events ...")
        (generate or _generate)(config, plan.seed)
        done.append(f"regenerated the events (seed {plan.seed})")
        say(done[-1])
    if plan.retrawl:
        say("re-trawling (a few seconds) ...")
        report = (trawl or _trawl)(config)
        done.append(f"re-trawled: {report.get('findings', report.get('findings_total', '?'))} findings")
        say(done[-1])
    return done


def _generate(config: AppConfig, seed: int) -> dict:
    from statpivot.generate import generate

    return generate(config.data_dir, seed=seed)


def _trawl(config: AppConfig) -> dict:
    """Trawl with whatever is now in the state database (nothing, after a clear)."""
    from statpivot.__main__ import CURATION
    from statpivot.ontology import load_entity_map
    from statpivot.retrawl import run_trawl
    from statpivot.state import StateStore

    state = StateStore(config.state_db)
    return run_trawl(config, load_entity_map(config.schema_dir, CURATION), state).report


def server_may_be_running(port: int) -> bool:
    """Best effort: is something listening where the app serves? The state file is open while it runs."""
    import socket

    with socket.socket() as probe:
        probe.settimeout(0.3)
        return probe.connect_ex(("127.0.0.1", port)) == 0



def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--state", choices=("keep", "trails", "clear"), help="what to do with the analysts' record")
    parser.add_argument("--regenerate", action=argparse.BooleanOptionalAction, default=None,
                        help="regenerate the synthetic events (default: ask)")
    parser.add_argument("--audit", action=argparse.BooleanOptionalAction, default=None,
                        help="delete the model audit log (default: ask)")
    parser.add_argument("--seed", type=int, default=7, help="seed when regenerating the events")
    parser.add_argument("--no-backup", action="store_true", help="do not keep a backup of the state database")
    parser.add_argument("--no-retrawl", action="store_true", help="do not re-trawl afterwards")
    parser.add_argument("--yes", action="store_true",
                        help="take the default for every question; deleting the record still needs typing 'reset'")
    parser.add_argument("--dry-run", action="store_true", help="say what would happen and do nothing")
    parser.add_argument("--port", type=int, default=8765, help="port to check for a running server")


def run(config: AppConfig, args: argparse.Namespace, asker: Asker | None = None,
        trawl: Callable[[AppConfig], dict] | None = None,
        generate: Callable[[AppConfig, int], dict] | None = None) -> int:
    asker = asker or Asker(assume_yes=args.yes)
    say = asker.say
    counts = summarise_state(config.state_db)
    say("Current state")
    for line in describe(config, counts):
        say("  " + line)
    if not args.dry_run and server_may_be_running(args.port):
        say("")
        say(f"! Something is listening on port {args.port}. If that is the app, stop it first: it holds the state "
            "database open, and its page would show a state that no longer exists.")
        if not asker.yes("Carry on anyway?", False):
            say("Cancelled. Nothing was changed.")
            return 1
    plan = decide(config, counts, args, asker)
    show(plan, config, say)
    if args.dry_run:
        say("")
        say("Dry run: nothing was changed.")
        return 0
    destructive = plan.state in ("clear", "trails") or plan.regenerate or plan.audit
    if not destructive and not plan.retrawl:
        say("")
        say("Nothing to do.")
        return 0
    if plan.state == "clear" and counts is not None and any(counts[t] for t, _ in COUNTS):
        if not asker.confirm_word("reset", "Everything analysts recorded will be deleted."):
            say("Cancelled. Nothing was changed.")
            return 1
    elif destructive and not asker.yes("Go ahead?", True):
        say("Cancelled. Nothing was changed.")
        return 1
    done = apply(plan, config, say, trawl, generate)
    say("")
    say("Done. " + "; ".join(done) + ("." if done else ""))
    say("Start the app with `python -m statpivot serve`, or press 'Re-trawl now' if it is already running.")
    return 0

