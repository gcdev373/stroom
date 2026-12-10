"""The reset command asks before deciding anything, never deletes the record without a typed 'reset', keeps a backup, and
re-trawls after. Everything here runs without a generated world: the trawl and generation are replaced by recorders."""

import argparse
from datetime import datetime

from statpivot import reset
from statpivot.config import load_config
from statpivot.state import StateStore


def _config(tmp_path):
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "events.parquet").write_text("x")
    return load_config({"STATPIVOT_DATA_DIR": str(tmp_path / "data"), "STATPIVOT_STATE_DB": str(tmp_path / "state.sqlite"),
                        "STATPIVOT_AUDIT_DIR": str(tmp_path / "audit")})


def _record_something(config):
    state = StateStore(config.state_db)
    state.add_rule("known_behaviour", {"entity_dim": "system", "entity": "Payroll", "ceiling": 50}, "me",
                   datetime(2026, 11, 12), "f1", None, "ok")
    state.annotate("user", "u1", "watch", "odd", "me", "f1")
    state.create_group(["a", "b"], "My group", "me")


def _args(**over):
    base = dict(state=None, regenerate=None, audit=None, seed=7, no_backup=False, no_retrawl=False, yes=False,
                dry_run=False, port=59999)
    return argparse.Namespace(**{**base, **over})


class Script:
    """Scripted answers; records what was asked and said."""

    def __init__(self, *answers):
        self.answers, self.asked, self.said = list(answers), [], []

    def asker(self, assume_yes=False):
        def ask(prompt):
            self.asked.append(prompt)
            return self.answers.pop(0) if self.answers else ""
        return reset.Asker(ask=ask, say=self.said.append, assume_yes=assume_yes)


def _run(config, args, *answers):
    script = Script(*answers)
    calls = {"trawl": 0, "generate": []}
    code = reset.run(config, args, script.asker(args.yes),
                     trawl=lambda c: calls.__setitem__("trawl", calls["trawl"] + 1) or {"findings": 3},
                     generate=lambda c, seed: calls["generate"].append(seed) or {})
    return code, script, calls


def test_the_current_state_is_counted_not_guessed(tmp_path):
    config = _config(tmp_path)
    assert reset.summarise_state(config.state_db) is None
    _record_something(config)
    counts = reset.summarise_state(config.state_db)
    assert counts["active_rules"] == 1 and counts["annotations"] == 1 and counts["incident_groups"] == 1


def test_with_nothing_recorded_it_asks_nothing_about_the_record(tmp_path):
    config = _config(tmp_path)
    code, script, calls = _run(config, _args(), "n")           # only: regenerate? no
    assert code == 0 and calls["trawl"] == 1
    assert not any("analysts have recorded" in line for line in script.said)
    assert not any("backup" in p for p in script.asked)


def test_a_wrong_word_cancels_and_deletes_nothing(tmp_path):
    config = _config(tmp_path)
    _record_something(config)
    code, script, calls = _run(config, _args(), "clear", "y", "n", "yes please")
    assert code == 1 and config.state_db.is_file() and calls["trawl"] == 0
    assert reset.summarise_state(config.state_db)["active_rules"] == 1
    assert any("Cancelled" in line for line in script.said)


def test_typing_reset_backs_up_clears_and_retrawls(tmp_path):
    config = _config(tmp_path)
    _record_something(config)
    code, _, calls = _run(config, _args(), "clear", "y", "n", "reset")
    assert code == 0 and calls["trawl"] == 1
    assert not config.state_db.exists() or reset.summarise_state(config.state_db)["active_rules"] == 0
    backups = list(tmp_path.glob("state-backup-*.sqlite"))
    assert len(backups) == 1 and reset.summarise_state(backups[0])["active_rules"] == 1


def test_yes_takes_the_defaults_but_never_the_deletion(tmp_path):
    config = _config(tmp_path)
    _record_something(config)
    code, script, calls = _run(config, _args(yes=True))        # defaults: keep the record, keep the events, re-trawl
    assert code == 0 and calls["trawl"] == 1 and calls["generate"] == []
    assert reset.summarise_state(config.state_db)["active_rules"] == 1
    # Asking for the deletion with --yes still needs the typed word, which --yes cannot supply.
    code, script, calls = _run(config, _args(yes=True, state="clear", regenerate=False, audit=False), "no")
    assert code == 1 and config.state_db.is_file() and any("type 'reset'" in p for p in script.asked)


def test_a_dry_run_changes_nothing_and_says_what_it_would_do(tmp_path):
    config = _config(tmp_path)
    _record_something(config)
    code, script, calls = _run(config, _args(dry_run=True, state="clear", regenerate=True, audit=True))
    assert code == 0 and calls == {"trawl": 0, "generate": []} and config.state_db.is_file()
    text = "\n".join(script.said)
    assert "DELETE the state database" in text and "regenerate the synthetic events" in text and "Dry run" in text


def test_trails_only_keeps_decisions_and_rules(tmp_path):
    config = _config(tmp_path)
    _record_something(config)
    StateStore(config.state_db).save_session("t-1", "f1", "me", [{"type": "question"}])
    assert reset.summarise_state(config.state_db)["sessions"] == 1
    code, _, _ = _run(config, _args(state="trails", regenerate=False, audit=False), "y")
    counts = reset.summarise_state(config.state_db)
    assert code == 0 and counts["sessions"] == 0 and counts["active_rules"] == 1 and counts["incident_groups"] == 1


def test_regenerating_with_the_record_kept_warns_that_decisions_may_not_match(tmp_path):
    config = _config(tmp_path)
    _record_something(config)
    _, script, calls = _run(config, _args(state="keep", regenerate=True, audit=False, seed=11), "y")
    assert calls["generate"] == [11] and any("may no longer exist" in line for line in script.said)


def test_not_retrawling_after_clearing_is_called_out(tmp_path):
    config = _config(tmp_path)
    _record_something(config)
    _, script, calls = _run(config, _args(state="clear", regenerate=False, audit=False, no_retrawl=True,
                                          no_backup=True), "reset")
    assert calls["trawl"] == 0 and any("will still reflect" in line for line in script.said)


def test_the_audit_log_is_only_asked_about_when_there_is_one(tmp_path):
    config = _config(tmp_path)
    _, script, _ = _run(config, _args(), "n")
    assert not any("audit log?" in p.lower() or "delete the model" in line for p in script.asked for line in script.said)
    config.audit_dir.mkdir()
    (config.audit_dir / "llm-1.jsonl").write_text("{}")
    _run(config, _args(), "n", "y", "y")
    assert not config.audit_dir.exists()


def test_a_bad_answer_is_asked_again(tmp_path):
    config = _config(tmp_path)
    _record_something(config)
    _, script, _ = _run(config, _args(regenerate=False, audit=False), "banana", "keep", "y")
    assert any("Please answer one of" in line for line in script.said)
    assert reset.summarise_state(config.state_db)["active_rules"] == 1

