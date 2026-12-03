"""Synthetic event generator.

Produces a repeatable (seeded) estate of users, systems and feeds with daily/weekly rhythm, plus the planted
stories in :mod:`statpivot.world`. Events are written as a flat Parquet table whose columns are the dimensions
in the entity map; :func:`to_event_logging` renders any row back into an event-logging JSON event so the same
data can be fed to Stroom via event-json's XSLT.
"""

from __future__ import annotations

import csv
import math
import random
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterator

import duckdb

from statpivot import gen_security, world
from statpivot.world import ActionMix, SystemSpec

COLUMNS = [
    "event_id", "event_time", "receipt_time", "feed", "generator", "system_name", "system_environment",
    "device_host", "device_site", "client_ip", "user_id", "user_department", "action", "type_id",
    "object_type", "object_name", "outcome_success", "description",
    "src_host", "dest_host", "dest_port", "src_ip", "command", "logon_reason", "logon_type", "alert_severity",
]


class Generator:
    """Builds the synthetic world for ``weeks`` weeks from :data:`world.START`."""

    def __init__(self, seed: int = 7, users: int = 2400, weeks: int = world.DEFAULT_WEEKS):
        self.rng = random.Random(seed)
        # The later stories draw from their own stream, so adding one never changes the data of the earlier ones.
        self.extra_rng = random.Random(f"{seed}-extra")
        self.weeks = weeks
        self.days = weeks * 7
        self.stories = {story.key: story for story in world.stories(weeks)}
        self.users = [f"u{n:04d}" for n in range(1, users + 1)]
        self.department = {user: self.rng.choice(world.DEPARTMENTS) for user in self.users}
        self.department["u0117"] = "Sales"
        self.client_ip = {user: f"10.{20 + n // 250}.{n % 250}.{self.rng.randint(2, 250)}"
                          for n, user in enumerate(self.users)}
        self.pools = {spec.name: self._pool(spec) for spec in world.SYSTEMS}
        if "u0117" not in self.pools["Document Store"]:
            self.pools["Document Store"].append("u0117")
        self._next_id = 0
        self.rows: list[list[Any]] = []

    # ------------------------------------------------------------------ helpers

    def _pool(self, spec: SystemSpec) -> list[str]:
        return [user for user in self.users
                if self.department[user] in spec.departments and self.rng.random() < spec.pool_fraction]

    def _poisson(self, lam: float) -> int:
        if lam <= 0:
            return 0
        if lam > 30:
            return max(0, round(self.rng.gauss(lam, math.sqrt(lam))))
        limit, k, product = math.exp(-lam), 0, 1.0
        while True:
            product *= self.rng.random()
            if product <= limit:
                return k
            k += 1

    def _time_in_day(self, day: datetime, hours: list[int] | None = None) -> datetime:
        weights = hours or (world.WEEKDAY_HOURS if day.weekday() < 5 else world.WEEKEND_HOURS)
        hour = self.rng.choices(range(24), weights=weights)[0]
        return day + timedelta(hours=hour, seconds=self.rng.randint(0, 3599))

    def _receipt(self, feed: str, event_time: datetime) -> datetime:
        median = world.FEED_DELAY_MEDIAN_S[feed]
        late = self.stories["late_feed"]
        if feed == "FEED-APPS" and late.start <= event_time < late.end:
            median = 2700.0
        scan = self.stories["scan_and_pivot"]
        if feed == "FEED-NET" and scan.start <= event_time < scan.end + timedelta(hours=1):
            median = 1200.0                      # the network feed backed up while the attack was running
        delay = median * math.exp(self.rng.gauss(0, 0.5))
        return event_time + timedelta(seconds=delay)

    def emit(self, spec: SystemSpec, event_time: datetime, user: str, action: str, type_id: str,
             object_type: str | None, object_name: str | None, success: bool = True,
             description: str | None = None, **extra: Any) -> None:
        """Record one event, applying feed-level effects (outage, latency).

        ``extra`` carries the network, process and authentication detail columns (src_host, dest_host, dest_port,
        src_ip, command, logon_reason, logon_type, alert_severity) and may override the device and client address.
        """
        outage = self.stories["feed_outage"]
        if spec.feed == "FEED-IDP" and outage.start <= event_time < outage.end:
            return  # the forwarder was down: the event happened but was never received
        # Draw exactly what a written event would draw, so that suppressing one never shifts the random stream (and so
        # never changes the data of the other stories).
        receipt, device = self._receipt(spec.feed, event_time), self.rng.choice(spec.hosts)
        if self._not_logged(spec, action, event_time):
            return  # the system ran, but stopped writing this kind of event
        self._next_id += 1
        department = (None if user is None else
                      self.department.get(user, "Service Accounts" if user.startswith("svc") else "IT"))
        self.rows.append([
            f"e{self._next_id:08d}", event_time, receipt, spec.feed,
            spec.generator, spec.name, "Production", device, spec.site,
            extra.get("client_ip") or self.client_ip.get(user, "10.250.0.10"), user, department, action, type_id,
            object_type, object_name, success, description,
            extra.get("src_host"), extra.get("dest_host"), extra.get("dest_port"), extra.get("src_ip"),
            extra.get("command"), extra.get("logon_reason"), extra.get("logon_type"), extra.get("alert_severity"),
        ])

    def _not_logged(self, spec: SystemSpec, action: str, when: datetime) -> bool:
        """Event types a system has stopped (or mostly stopped) writing, for the data-source health stories."""
        quiet = self.stories["search_gone_quiet"]
        if spec.name == "HR Portal" and action == "Search" and quiet.start <= when:
            return True
        collapsed = self.stories["export_collapsed"]
        if spec.name == "Payroll" and action == "Export" and collapsed.start <= when:
            return self.extra_rng.random() > 0.1    # about one record in ten is still written
        return False

    # ------------------------------------------------------------------ behaviour

    def run(self) -> None:
        """Generate every day of normal behaviour, then layer the planted stories on top."""
        for offset in range(self.days):
            day = world.START + timedelta(days=offset)
            active_today: set[str] = set()
            for spec in world.SYSTEMS:
                active_today |= self._system_day(spec, day)
            active_today |= self._new_system_day(day)
            self._identity_day(day, active_today)
            self._admin_changes(day)
            gen_security.background(self, day)
        self._reporting_spike()
        self._slow_exfil()
        self._new_event_type()
        self._night_exports()
        gen_security.scan_and_pivot(self)
        gen_security.password_spray(self)

    def _new_system_day(self, day: datetime) -> set[str]:
        """Expenses (a normal application going live) and Badge Reader (a thin integration) from their first day."""
        start = self.stories["new_systems"].start.replace(hour=0, minute=0, second=0, microsecond=0)
        main_rng, self.rng = self.rng, self.extra_rng
        try:
            if day >= start:
                expenses = world.EXPENSES
                if expenses.name not in self.pools:
                    self.pools[expenses.name] = self._pool(expenses)
                self._system_day(expenses, day)
            if day >= start + timedelta(days=3) and day.weekday() < 5:
                for _ in range(self._poisson(40)):
                    self.emit(world.BADGE_READER, self._time_in_day(day),
                              "u%04d" % self.rng.randint(1, len(self.users)), "Authenticate", "BadgeSwipe", "Object",
                              "door-%02d" % self.rng.randint(1, 4), dest_host="badge-gw-01")
        finally:
            self.rng = main_rng
        return set()      # the new systems' users are not added to the identity activity, which keeps its data as it was

    def _system_day(self, spec: SystemSpec, day: datetime) -> set[str]:
        probability = spec.weekday_active if day.weekday() < 5 else spec.weekend_active
        # Lists, not sets: set iteration order of strings varies between processes (hash randomisation),
        # which would make the "same seed, same data" guarantee false.
        active = [user for user in self.pools[spec.name] if self.rng.random() < probability]
        for user in active:
            for mix in spec.actions:
                for _ in range(self._poisson(mix.per_user)):
                    self._emit_mix(spec, mix, self._time_in_day(day), user)
        return set(active)

    def _emit_mix(self, spec: SystemSpec, mix: ActionMix, when: datetime, user: str) -> None:
        obj = self.rng.choice(mix.objects) if mix.objects else None
        self.emit(spec, when, user, mix.action, mix.type_id, mix.object_type, obj)

    def _identity_day(self, day: datetime, active: set[str]) -> None:
        for user in sorted(active):
            for _ in range(1 + self._poisson(0.6)):
                success = self.rng.random() > 0.03
                self.emit(world.IDENTITY, self._time_in_day(day), user, "Authenticate",
                          "Logon" if success else "LogonFailed", "Object", None, success,
                          src_ip=self.client_ip.get(user, "10.250.0.10"), logon_type="Interactive",
                          logon_reason=None if success else "IncorrectPassword")

    def _admin_changes(self, day: datetime) -> None:
        """Routine change background, so 'what changed just before?' has a baseline too."""
        if day.weekday() >= 5:
            return
        for _ in range(self._poisson(2.0)):
            spec = self.rng.choice(world.SYSTEMS)
            when = self._time_in_day(day)
            item = self.rng.choice(["log-level", "session-timeout", "feature-flags", "cache-size"])
            self.emit(spec, when, self.rng.choice(world.ADMINS), "Update", "UpdateConfig", "Configuration",
                      item, description=f"Routine change to {item}")

    # ------------------------------------------------------------------ planted stories

    def _reporting_spike(self) -> None:
        story = self.stories["reporting_spike"]
        reporting = next(spec for spec in world.SYSTEMS if spec.name == "Reporting")
        change_time = story.start.replace(hour=7, minute=40)
        self.emit(reporting, change_time, "adm03", "Update", "UpdateConfig", "Configuration",
                  "homepage-dashboard",
                  description="Embed 'Sales KPI' dashboard in intranet home page")
        crowd = self.rng.sample(self.users, min(1750, int(len(self.users) * 0.73)))
        hours = [0] * 8 + [40, 55, 45, 30, 35, 30, 25, 20, 15, 10] + [0] * 6
        for user in crowd:
            for _ in range(1 + self._poisson(0.4)):
                when = self._time_in_day(story.start.replace(hour=0), hours)
                self.emit(reporting, when, user, "View", "ViewDashboard", "Document", "Sales KPI")

    def _slow_exfil(self) -> None:
        story = self.stories["slow_exfil"]
        store = next(spec for spec in world.SYSTEMS if spec.name == "Document Store")
        restricted = [f"Folder {n:02d}" for n in range(41, 61)]
        total_days = (story.end - story.start).days + 1
        for index in range(total_days):
            day = story.start + timedelta(days=index)
            if day.weekday() >= 5:
                continue
            for _ in range(self._poisson(0.6 + 0.45 * index)):
                folder = self.rng.choice(restricted)
                self.emit(store, self._time_in_day(day), "u0117", "Export", "DownloadDocument", "Document",
                          folder)

    def _night_exports(self) -> None:
        """u0117 bulk-exports restricted folders at 02:10-03:40 on a Saturday: an actor, an object set and a time
        that are all unusual for them, with the system-level volume still small."""
        story = self.stories["night_exports"]
        store = next(spec for spec in world.SYSTEMS if spec.name == "Document Store")
        folders = [f"Folder {n:02d}" for n in range(41, 61)]
        span = int((story.end - story.start).total_seconds())
        for index in range(28):
            when = story.start + timedelta(seconds=int(span * index / 28) + self.rng.randint(0, 60))
            self.emit(store, when, "u0117", "Export", "DownloadDocument", "Document", folders[index % len(folders)])

    def _new_event_type(self) -> None:
        story = self.stories["new_event_type"]
        payroll = next(spec for spec in world.SYSTEMS if spec.name == "Payroll")
        finance = [user for user in self.pools["Payroll"] if self.department[user] == "Finance"][:12]
        finance = finance or self.pools["Payroll"] or ["svc-payroll"]
        for _ in range(38):
            when = story.start + timedelta(seconds=self.rng.randint(0, 7199))
            self.emit(payroll, when, self.rng.choice(finance), "Update", "BulkAmendPayment", "Object",
                      self.rng.choice(payroll.actions[1].objects))

    # ------------------------------------------------------------------ output

    def write_parquet(self, path: Path) -> int:
        """Write all events, ordered by event time, as Parquet. Returns the row count."""
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", suffix=".csv", newline="", delete=False) as handle:
            writer = csv.writer(handle)
            writer.writerow(COLUMNS)
            writer.writerows(self.rows)
            csv_path = handle.name
        try:
            con = duckdb.connect()
            types = {column: "VARCHAR" for column in COLUMNS}
            types.update(event_time="TIMESTAMP", receipt_time="TIMESTAMP", outcome_success="BOOLEAN")
            con.execute(
                f"COPY (SELECT * FROM read_csv(?, header=true, columns={_struct(types)}) ORDER BY event_time) "
                f"TO '{_sql_path(path)}' (FORMAT parquet)", [csv_path])
            return con.execute(f"SELECT count(*) FROM '{_sql_path(path)}'").fetchone()[0]
        finally:
            Path(csv_path).unlink(missing_ok=True)


def _struct(types: dict[str, str]) -> str:
    return "{" + ", ".join(f"'{name}': '{kind}'" for name, kind in types.items()) + "}"


def _sql_path(path: Path) -> str:
    return str(path).replace("'", "''")


def _iso(value: datetime) -> str:
    return value.strftime("%Y-%m-%dT%H:%M:%S.") + f"{value.microsecond // 1000:03d}Z"


def to_event_logging(row: dict[str, Any]) -> dict[str, Any]:
    """Render a flat event row as an event-logging JSON ``Event`` (the shape event-json's XSLT accepts)."""
    obj = None
    if row.get("object_name"):
        obj = {row.get("object_type") or "Object": {"Name": row["object_name"]}}
    outcome = {"Success": bool(row.get("outcome_success", True))}
    action = row["action"]
    if action == "Authenticate":
        detail: dict[str, Any] = {
            "Action": "Logon", "User": {"Id": row["user_id"]}, "Outcome": outcome}
    elif action == "Export":
        detail = {"Source": [obj] if obj else None, "Outcome": outcome}
    elif action == "Update":
        detail = {"After": [obj] if obj else None, "Outcome": outcome}
    elif action == "Search":
        detail = {"Query": {"Raw": row.get("object_name") or ""}, "Outcome": outcome}
    else:
        detail = {"MultiObject": [obj] if obj else None, "Outcome": outcome}
    detail = {key: value for key, value in detail.items() if value is not None}
    event_detail: dict[str, Any] = {"TypeId": row["type_id"], action: detail}
    if row.get("description"):
        event_detail["Description"] = row["description"]
    return {
        "EventTime": {"TimeCreated": _iso(row["event_time"])},
        "EventSource": {
            "System": {"Name": row["system_name"], "Environment": row["system_environment"]},
            "Generator": row["generator"],
            "Device": {"HostName": row["device_host"], "Location": {"Site": row["device_site"]}},
            "Client": {"IPAddress": row["client_ip"]},
            "User": {"Id": row["user_id"], "Groups": {"Group": [{"Id": row["user_department"]}]}},
            "EventId": row["event_id"],
        },
        "EventDetail": event_detail,
    }


def iter_event_logging(events_path: Path, limit: int | None = None) -> Iterator[dict[str, Any]]:
    """Yield event-logging JSON events from the generated Parquet file."""
    con = duckdb.connect()
    sql = f"SELECT * FROM '{_sql_path(events_path)}' ORDER BY event_time"
    if limit:
        sql += f" LIMIT {int(limit)}"
    cursor = con.execute(sql)
    names = [column[0] for column in cursor.description]
    while batch := cursor.fetchmany(5000):
        for values in batch:
            yield to_event_logging(dict(zip(names, values)))


def generate(data_dir: Path, seed: int = 7, users: int = 2400, weeks: int = world.DEFAULT_WEEKS) -> dict[str, Any]:
    """Generate the synthetic world into ``data_dir/events.parquet`` and return a summary."""
    generator = Generator(seed=seed, users=users, weeks=weeks)
    generator.run()
    count = generator.write_parquet(data_dir / "events.parquet")
    return {
        "events": count,
        "users": users,
        "weeks": weeks,
        "start": world.START.isoformat(),
        "end": (world.START + timedelta(weeks=weeks)).isoformat(),
        "stories": [story.key for story in world.stories(weeks)],
    }
