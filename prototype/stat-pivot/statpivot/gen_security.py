"""Synthetic network, endpoint and authentication activity, and the two planted attack stories.

Kept apart from :mod:`statpivot.generate` so that module stays about business activity. Background traffic matters:
a scan only stands out statistically if ordinary hosts normally touch a handful of ports, so every workstation makes
routine connections to the servers it uses, a few failed logons happen as they do in any estate, and servers see a
trickle of routine administrative commands.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from statpivot import world

if TYPE_CHECKING:
    from statpivot.generate import Generator


def _conn(gen: "Generator", when: datetime, src: str, dest_host: str, port: int, allowed: bool,
          user: str | None = None) -> None:
    """One firewall connection record: a Network event, Permit or Deny. A connection has no user unless one is
    named (a service account's outbound transfer is attributable; a workstation's connection attempt is not)."""
    gen.emit(world.FIREWALL, when, user, "Network", "FirewallPermit" if allowed else "FirewallDeny", "Object",
             f"{dest_host}:{port}", success=allowed, src_host=src, dest_host=dest_host, dest_port=str(port),
             src_ip=src)


def background(gen: "Generator", day: datetime) -> None:
    """Ordinary traffic for one day: connections, the odd failed logon, and routine server commands."""
    weekday = day.weekday() < 5
    servers = list(world.SERVERS.items())
    for workstation in world.WORKSTATIONS:
        for _ in range(gen._poisson(30 if weekday else 4)):               # noqa: SLF001
            host, (_, ports) = gen.rng.choice(servers)
            when = gen._time_in_day(day)                                   # noqa: SLF001
            _conn(gen, when, workstation, host, gen.rng.choice(ports), allowed=gen.rng.random() > 0.01)
        for _ in range(gen._poisson(1.0 if weekday else 0.1)):             # noqa: SLF001
            host = gen.rng.choice(list(world.SERVERS))                     # a mistyped password, now and then
            gen.emit(world.IDENTITY, gen._time_in_day(day), f"u{gen.rng.randint(1, 2400):04d}", "Authenticate",
                     "LogonFailed", "Object", None, success=False, src_host=workstation, dest_host=host,
                     logon_reason="IncorrectPassword", logon_type="Interactive", src_ip=workstation)
    if weekday:
        for _ in range(gen._poisson(14)):                                  # noqa: SLF001
            host = gen.rng.choice(list(world.SERVERS))
            gen.emit(world.OS_AUDIT, gen._time_in_day(day), gen.rng.choice(world.ADMINS), "Process",
                     "ProcessExecute", "Object", host, dest_host=host, command=gen.rng.choice(world.ROUTINE_COMMANDS))


def scan_and_pivot(gen: "Generator") -> None:
    """wks-0412 scans a finance server and a subnet, then logs on as a service account and misbehaves."""
    src, target = "wks-0412", "srv-fin-01"
    start = gen.stories["scan_and_pivot"].start
    # 1. Port scan: ~600 distinct ports on one server in 15 minutes, nearly all denied.
    for index in range(600):
        when = start + timedelta(seconds=int(900 * index / 600) + gen.rng.randint(0, 1))
        _conn(gen, when, src, target, 1000 + index * 7, allowed=index % 150 == 0)
    # 2. Sweep: one port across 40 hosts.
    for index, host in enumerate(world.SUBNET_HOSTS[:40]):
        _conn(gen, start + timedelta(minutes=18, seconds=index * 3), src, host, 445, allowed=False)
    # 3. Three failed logons as a service account, then a success, then elevation.
    logon = start + timedelta(minutes=26)
    for attempt in range(3):
        gen.emit(world.IDENTITY, logon + timedelta(seconds=attempt * 20), "svc-backup", "Authenticate", "LogonFailed",
                 "Object", None, success=False, src_host=src, dest_host=target, logon_reason="IncorrectPassword",
                 logon_type="Network", src_ip=src)
    ok = logon + timedelta(seconds=70)
    for offset, action, type_id in ((0, "Logon", "Logon"), (3, "ElevatePrivilege", "ElevatePrivilege")):
        gen.emit(world.IDENTITY, ok + timedelta(minutes=offset), "svc-backup", "Authenticate", type_id, "Object", None,
                 src_host=src, dest_host=target, logon_type="Network", src_ip=src)
    # 4. Suspicious commands on the server.
    for index, (command, args) in enumerate(world.SUSPICIOUS_COMMANDS):
        gen.emit(world.OS_AUDIT, ok + timedelta(minutes=6 + index * 3), "svc-backup", "Process", "ProcessExecute",
                 "Object", target, src_host=src, dest_host=target, command=command, description=args)
    # 5. A service is installed, then data leaves the estate.
    gen.emit(world.OS_AUDIT, ok + timedelta(minutes=22), "svc-backup", "Install", "InstallService", "Object",
             "updsvc", dest_host=target, command="sc", description="New service 'updsvc' installed")
    for chunk in range(8):
        _conn(gen, ok + timedelta(minutes=24 + chunk), target, world.EXFIL_IP, 443, allowed=True, user="svc-backup")
    # 6. The IDS noticed; its feed ran late, so the alert reached us long after it happened.
    gen.emit(world.ENDPOINT, ok + timedelta(minutes=14), "edr", "Alert", "IDSAlert", "Object", target, success=False,
             src_host=src, dest_host=target, alert_severity="Major",
             description="Possible reconnaissance followed by credential use")


def password_spray(gen: "Generator") -> None:
    """One address tries a couple of passwords against 25 accounts; one succeeds from somewhere new."""
    start = gen.stories["password_spray"].start
    for index, user in enumerate(gen.users[400:424] + ["u0233"]):      # u0233 is one of the 25 accounts tried
        for attempt in range(2):
            when = start + timedelta(seconds=index * 35 + attempt * 400 + gen.rng.randint(0, 20))
            gen.emit(world.IDENTITY, when, user, "Authenticate", "LogonFailed", "Object", None, success=False,
                     src_ip=world.EXTERNAL_IP, logon_reason="IncorrectPassword", logon_type="Network",
                     client_ip=world.EXTERNAL_IP)
    victim, ok = "u0233", start + timedelta(minutes=17)
    gen.emit(world.IDENTITY, ok, victim, "Authenticate", "Logon", "Object", None, src_ip=world.EXTERNAL_IP,
             logon_type="Network", client_ip=world.EXTERNAL_IP)
    store = next(spec for spec in world.SYSTEMS if spec.name == "Document Store")
    for index in range(12):
        gen.emit(store, ok + timedelta(minutes=2 + index), victim, "Export", "DownloadDocument", "Document",
                 f"Folder {index + 1:02d}", src_ip=world.EXTERNAL_IP, client_ip=world.EXTERNAL_IP)
