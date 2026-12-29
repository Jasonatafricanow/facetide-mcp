"""Optional, read-only evidence source adapters.

The JSONL bridge is intentionally not an MR-MEM API client: each external
system must publish/transform evidence using its own verified contract.
Raw chat transcripts and health metrics never enter Facetide's database.
"""
from __future__ import annotations

import json
import os
from contextlib import closing
from datetime import UTC, date, datetime, time, timedelta, timezone, tzinfo
from pathlib import Path
from typing import Protocol
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

KINDS = frozenset({"fact", "user_statement", "inference"})
STATUSES = frozenset({"active", "superseded", "retracted"})
CHANGES = frozenset({"new", "stable", "receding"})


_FIXED_IANA_OFFSETS: dict[str, timedelta] = {
    "ETC/UTC": timedelta(0),
    "ETC/GMT": timedelta(0),
    "GMT": timedelta(0),
    "ASIA/SHANGHAI": timedelta(hours=8),
    "ASIA/CHONGQING": timedelta(hours=8),
    "ASIA/HARBIN": timedelta(hours=8),
    "ASIA/HONG_KONG": timedelta(hours=8),
    "ASIA/TAIPEI": timedelta(hours=8),
    "ASIA/SINGAPORE": timedelta(hours=8),
    "ASIA/TOKYO": timedelta(hours=9),
    "ASIA/SEOUL": timedelta(hours=9),
    "ASIA/KOLKATA": timedelta(hours=5, minutes=30),
}


def resolve_timezone(tz: str | tzinfo | None = None) -> tzinfo:
    if isinstance(tz, tzinfo):
        return tz
    spec = (
        tz if isinstance(tz, str) else os.environ.get("FACETIDE_TIMEZONE", "")
    ).strip()
    if not spec:
        return datetime.now().astimezone().tzinfo or UTC
    if spec.upper() in ("UTC", "Z"):
        return UTC
    if spec[0] in ("+", "-"):
        try:
            parsed_tz = datetime.fromisoformat(f"2000-01-01T00:00:00{spec}").tzinfo
        except ValueError as exc:
            raise ValueError(f"Invalid FACETIDE_TIMEZONE offset: {spec!r}") from exc
        if parsed_tz is None:
            raise ValueError(f"Invalid FACETIDE_TIMEZONE offset: {spec!r}")
        return parsed_tz
    try:
        return ZoneInfo(spec)
    except ZoneInfoNotFoundError as exc:
        fixed = _FIXED_IANA_OFFSETS.get(spec.upper())
        if fixed is not None:
            return timezone(fixed, name=spec)
        raise ValueError(f"Invalid FACETIDE_TIMEZONE: {spec!r}") from exc
    except ValueError as exc:
        raise ValueError(f"Invalid FACETIDE_TIMEZONE: {spec!r}") from exc


def _parse_iso_instant(value: str, tz: str | tzinfo | None = None) -> tuple[date, datetime]:
    if not isinstance(value, str) or not value or value != value.strip():
        raise ValueError("date must be ISO 8601")
    eff_tz = resolve_timezone(tz)
    if "T" not in value and "t" not in value and " " not in value:
        if len(value) != 10:
            raise ValueError("date must be ISO 8601")
        day = date.fromisoformat(value)
        if day.isoformat() != value:
            raise ValueError("date must be ISO 8601")
        instant = datetime.combine(day, time.min, tzinfo=eff_tz).astimezone(UTC)
        return day, instant
    if len(value) < 11 or value[4] != "-" or value[7] != "-":
        raise ValueError("date must be ISO 8601")
    parsed = datetime.fromisoformat(value)
    localized = (
        parsed.replace(tzinfo=eff_tz)
        if parsed.tzinfo is None
        else parsed.astimezone(eff_tz)
    )
    return localized.date(), localized.astimezone(UTC)


def calendar_date(value: str, tz: str | tzinfo | None = None) -> str:
    day, _ = _parse_iso_instant(value, tz=tz)
    return day.isoformat()


def occurred_sort_key(value: str, tz: str | tzinfo | None = None) -> datetime:
    _, instant = _parse_iso_instant(value, tz=tz)
    return instant


def period_utc_bounds(
    period_start: str,
    period_end: str,
    tz: str | tzinfo | None = None,
) -> tuple[str, str]:
    eff_tz = resolve_timezone(tz)
    start_day = date.fromisoformat(period_start)
    end_day = date.fromisoformat(period_end)
    if start_day.isoformat() != period_start or end_day.isoformat() != period_end:
        raise ValueError("period bounds must be YYYY-MM-DD")
    start_utc = datetime.combine(start_day, time.min, tzinfo=eff_tz).astimezone(UTC)
    end_utc = datetime.combine(
        end_day, time(23, 59, 59, 999999), tzinfo=eff_tz
    ).astimezone(UTC)
    start_fmt = (
        start_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
        if start_utc.microsecond == 0
        else start_utc.strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    )
    return start_fmt, end_utc.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def normalize_evidence(row: dict, domains: frozenset[str]) -> dict:
    if not isinstance(row, dict):
        raise ValueError("evidence must be an object")
    source_type, source_ref = row.get("source_type"), row.get("source_ref")
    if not all(isinstance(x, str) and x.strip() and len(x) <= 200 for x in (source_type, source_ref)):
        raise ValueError("evidence requires source_type and source_ref (max 200 chars)")
    day = calendar_date(row.get("occurred_at"))
    known = row.get("known_at")
    if known is not None:
        calendar_date(known)
    dims = row.get("domain_ids", [])
    if not isinstance(dims, list) or any(d not in domains for d in dims):
        raise ValueError("invalid evidence domain_ids")
    kind = row.get("evidence_kind", "fact")
    status = row.get("resolution_status", "active")
    change = row.get("change")
    if kind not in KINDS or status not in STATUSES or (change is not None and change not in CHANGES):
        raise ValueError("invalid evidence kind, status or change")
    summary = row.get("summary", "")
    if not isinstance(summary, str) or len(summary) > 500:
        raise ValueError("summary must be a string <= 500 characters")
    return {
        "source_type": source_type.strip(),
        "source_ref": source_ref.strip(),
        "occurred_at": row["occurred_at"],
        "known_at": known,
        "domain_ids": sorted(set(dims)),
        "evidence_kind": kind,
        "resolution_status": status,
        "change": change,
        "summary": summary,
    }


class EvidenceSource(Protocol):
    def query(self, period_start: str, period_end: str, domains: frozenset[str]) -> tuple[list[dict], list[str]]: ...


class EmptySource:
    def query(self, period_start: str, period_end: str, domains: frozenset[str]) -> tuple[list[dict], list[str]]:
        return [], []


class JsonlSource:
    """Read-only bridge: one JSON object per line, UTF-8, no network calls."""

    def __init__(self, path: str | Path):
        self.path = Path(path).expanduser()

    def query(self, period_start: str, period_end: str, domains: frozenset[str]) -> tuple[list[dict], list[str]]:
        if not self.path.exists():
            return [], [f"Evidence file is missing: {self.path}"]
        latest: dict[tuple[str, str], dict] = {}
        warnings: list[str] = []
        with self.path.open("r", encoding="utf-8") as stream:
            for line_number, line in enumerate(stream, 1):
                if not line.strip():
                    continue
                if line_number > 100_000:
                    warnings.append("Evidence file exceeded 100000 lines; remaining rows skipped")
                    break
                try:
                    item = normalize_evidence(json.loads(line), domains)
                    key = (item["source_type"], item["source_ref"])
                    # Later entries supersede older versions of the same source ref.
                    latest[key] = item
                except (ValueError, TypeError, KeyError) as exc:
                    if len(warnings) < 20:
                        warnings.append(f"line {line_number}: {exc}")
        items = [item for item in latest.values()
                 if period_start <= calendar_date(item["occurred_at"]) <= period_end]
        items.sort(
            key=lambda item: (
                occurred_sort_key(item["occurred_at"]),
                item["source_type"],
                item["source_ref"],
            )
        )
        return items, warnings



class HostBridgeSource:
    """Read-only imported source *projections* from approved host Agent tools.

    Explicitly not independently verified against the original provider. The
    provider's original records must remain under its own data authority.
    """

    def __init__(self, db_path: str | Path, allowed_providers: set[str]):
        self.db_path = Path(db_path)
        self.allowed_providers = {p.strip().lower() for p in allowed_providers}

    def query(self, period_start, period_end, domains):
        import sqlite3
        result, warnings = [], []
        with closing(sqlite3.connect(self.db_path)) as db:
            rows = db.execute("SELECT payload_json FROM host_bridge_evidence").fetchall()
        for (raw,) in rows:
            try:
                item = normalize_evidence(json.loads(raw), domains)
                # Revoking a subset of provider permissions immediately hides
                # previously cached events from that provider.
                provider = item["source_type"].removeprefix("bridge:")
                if not item["source_type"].startswith("bridge:") or provider not in self.allowed_providers:
                    continue
                if period_start <= calendar_date(item["occurred_at"]) <= period_end:
                    result.append(item)
            except (TypeError, ValueError, KeyError) as exc:
                warnings.append(f"Invalid host-bridged source: {exc}")
        if result:
            warnings.insert(0, "Host-bridged records have provider IDs but Facetide cannot independently revalidate provider contents; treat as provisional until source hydration.")
        return result, warnings[:20]
