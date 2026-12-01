"""The network and authentication detectors: attributed to the source, with a wide margin over background traffic."""

import duckdb
import pytest

from security_helpers import trawl_world
from statpivot.netdetect import NetSettings


@pytest.fixture(scope="module")
def trawled(tmp_path_factory, entity_map):
    data_dir = tmp_path_factory.mktemp("data")
    result, incidents, findings = trawl_world(data_dir, entity_map)
    return data_dir, result, incidents, findings


@pytest.mark.slow
def test_fan_out_is_attributed_to_the_scanning_host_not_the_firewall(trawled):
    _, _, _, findings = trawled
    scans = [f for f in findings if f[0] == "port_scan"]
    assert [(f[2], int(f[4])) for f in scans] == [("wks-0412", 602)]
    assert scans[0][1] == "host"                              # a host finding, not a system or feed finding


@pytest.mark.slow
def test_ordinary_workstations_never_look_like_scanners(trawled):
    data_dir, _, _, _ = trawled
    background_max = duckdb.connect().execute(
        f"SELECT max(p) FROM (SELECT src_host, date_trunc('hour', event_time) h, count(DISTINCT dest_port) p "
        f"FROM '{data_dir / 'events.parquet'}' WHERE action = 'Network' AND src_host LIKE 'wks-%' "
        f"AND src_host <> 'wks-0412' GROUP BY 1, 2)").fetchone()[0]
    assert background_max < NetSettings().min_ports / 2      # a wide margin, so the threshold is not fragile


@pytest.mark.slow
def test_spray_and_compromise_and_rare_commands_are_found(trawled):
    _, _, _, findings = trawled
    assert any(f[0] == "spray" and f[2] == "203.0.113.77" and int(f[4]) == 25 for f in findings)
    assert any(f[0] == "compromise" and f[2] == "svc-backup" and f[3] == "wks-0412" for f in findings)
    assert any(f[0] == "compromise" and f[2] == "u0233" and f[3] == "203.0.113.77" for f in findings)
    # Findings are one per host per day, so one rare command stands for the day; every command is in the detector
    # table, which is what the chain reads. Routine commands are never novelty.
    assert any(f[0] == "rare_command" and f[2] == "srv-fin-01" for f in findings)
    data_dir = trawled[0]
    import duckdb
    from statpivot.netdetect import build_rare_commands

    con = duckdb.connect()
    con.execute(f"CREATE VIEW events AS SELECT * FROM '{data_dir / 'events.parquet'}'")
    con.execute("SET VARIABLE data_end = TIMESTAMP '2026-11-15'")
    build_rare_commands(con, 14, NetSettings())
    rare = {row[0] for row in con.execute("SELECT command FROM rare_commands WHERE dest_host = 'srv-fin-01'").fetchall()}
    assert rare == {"whoami", "net", "certutil", "powershell", "sc"}
    assert not rare & {"ping", "nslookup", "ipconfig", "tasklist", "systeminfo"}


@pytest.mark.slow
def test_only_the_planted_sources_are_flagged(trawled):
    """No ordinary workstation, account or address is reported as a scan, spray or compromise."""
    _, _, _, findings = trawled
    flagged = {(f[0], f[2]) for f in findings if f[0] in ("port_scan", "host_sweep", "spray", "compromise")}
    assert flagged == {("port_scan", "wks-0412"), ("spray", "203.0.113.77"), ("compromise", "svc-backup"),
                       ("compromise", "u0233")}
