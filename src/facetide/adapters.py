"""Optional read-only upstream sources.

MR-Mem v0.2 export contract: POST /v1/export/memories via MrMemClient (or
built-in zero-dependency stdlib HTTP client on Python 3.11+ / minimal installs).
Direct SQLite file access to MR-Mem stores has been retired.
"""
from __future__ import annotations

import ipaddress
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Iterable

from .sources import calendar_date, normalize_evidence

_MAX_EXPORT_LIMIT = 200
_CONTAINER_HOST_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")


def _is_local_or_private_host(hostname: str) -> bool:
    """Allow loopback, RFC1918 private nets, .local, and single-label container names."""
    host = hostname.strip().lower().rstrip(".")
    if not host:
        return False
    if host in ("localhost", "host.docker.internal") or host.endswith(".local"):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        # Single-label container/service DNS name (e.g. mr-mem-aml, nutrition-mcp).
        # Require at least one letter to reject numeric-only decimal IP tricks.
        return (
            "." not in host
            and ":" not in host
            and any(ch.isalpha() for ch in host)
            and bool(_CONTAINER_HOST_RE.match(host))
        )
    if ip.is_loopback or ip.is_link_local:
        return True
    if isinstance(ip, ipaddress.IPv4Address):
        return bool(ip.is_private)
    return bool(ip.is_private)


def _validate_http_url(
    url: str,
    *,
    require_path: str | None = None,
    error_message: str,
) -> tuple[str, str]:
    if not isinstance(url, str) or not url.strip():
        raise ValueError(error_message)
    cleaned = url.strip()
    parsed = urllib.parse.urlsplit(cleaned)
    if (
        parsed.scheme not in {"https", "http"}
        or not parsed.netloc
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError(error_message)
    if parsed.scheme == "http" and not _is_local_or_private_host(parsed.hostname):
        raise ValueError(error_message)
    if require_path is not None and parsed.path != require_path:
        raise ValueError(error_message)
    return cleaned.rstrip("/") if require_path is None else cleaned, parsed.hostname


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise OSError(f"HTTP redirects are forbidden (status {code})")


class _HttpStatusError(RuntimeError):
    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = int(status_code)


class _FallbackMrMemHttpClient:
    """Zero-dependency stdlib HTTP transport for MR-Mem TrueSpan v4.1+ & legacy v0.2 export."""

    def __init__(
        self,
        base_url: str,
        hostname: str,
        *,
        timeout: float = 15.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._hostname = hostname
        self.timeout = float(timeout)
        handlers: list[urllib.request.BaseHandler] = [_NoRedirectHandler()]
        if _is_local_or_private_host(hostname):
            handlers.append(urllib.request.ProxyHandler({}))
        self._opener = urllib.request.build_opener(*handlers)

    def post_json(
        self,
        path: str,
        body: dict[str, Any],
        *,
        token: str | None = None,
        extra_headers: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        headers: dict[str, str] = {
            "Accept": "application/json",
            "Content-Type": "application/json; charset=utf-8",
        }
        if extra_headers:
            headers.update(extra_headers)
        if token:
            headers["Authorization"] = f"Bearer {token}"
        req = urllib.request.Request(
            f"{self.base_url}{path}",
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            try:
                err_body = exc.read().decode("utf-8", errors="replace")[:300]
            except Exception:
                err_body = str(exc.reason)
            finally:
                exc.close()
            raise _HttpStatusError(exc.code, f"HTTP {exc.code} from {path}: {err_body}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise OSError(f"request to {path} failed: {exc}") from exc
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError(f"invalid JSON response from {path}") from exc
        if not isinstance(parsed, dict):
            raise ValueError(f"expected JSON object from {path}")
        return parsed

    def export_memories(
        self,
        *,
        user_id: str,
        occurred_from: str | None = None,
        occurred_to: str | None = None,
        active_only: bool = True,
        include_segments: bool = False,
        offset: int = 0,
        limit: int = 50,
        policy_profile: str = "production_assistant",
        token: str | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "user_id": user_id,
            "active_only": bool(active_only),
            "include_segments": bool(include_segments),
            "offset": int(offset),
            "limit": int(limit),
        }
        if occurred_from is not None:
            body["occurred_from"] = occurred_from
        if occurred_to is not None:
            body["occurred_to"] = occurred_to
        return self.post_json(
            "/v1/export/memories",
            body,
            token=token,
            extra_headers={"X-MRMem-Policy-Profile": policy_profile},
        )


class CompositeSource:
    def __init__(self, sources: Iterable):
        self.sources = list(sources)

    def query(self, period_start, period_end, domains):
        records, warnings = [], []
        seen = set()
        for source in self.sources:
            try:
                items, problems = source.query(period_start, period_end, domains)
                warnings.extend(problems)
                for item in items:
                    ident = (item["source_type"], item["source_ref"])
                    if ident not in seen:
                        seen.add(ident)
                        records.append(item)
                    else:
                        warnings.append(f"Duplicate evidence reference ignored: {ident}")
            except Exception as exc:
                warnings.append(f"{type(source).__name__} unavailable: {exc}")
        records.sort(key=lambda x: (x["occurred_at"], x["source_type"], x["source_ref"]))
        return records, warnings[:40]


class MrMemExportSource:
    """Read-only projection of MR-Mem v0.2 via POST /v1/export/memories.

    Uses ``mr_mem.client.MrMemClient`` when available (Python 3.12+ with
    ``mr-mem>=0.2.0`` installed) and falls back to a zero-dependency stdlib
    HTTP client speaking the identical wire contract on Python 3.11+.
    """

    def __init__(
        self,
        url: str,
        user_id: str,
        *,
        token: str | None = None,
        token_env: str = "FACETIDE_MRMEM_TOKEN",
        policy_profile: str = "production_assistant",
        max_items: int = 2000,
        timeout: float = 15.0,
        client: Any | None = None,
    ) -> None:
        if not isinstance(url, str) or not url.strip().lower().startswith(("http://", "https://")):
            raise ValueError(
                "Direct MR-Mem SQLite directory access is retired; "
                "pass an http(s):// mr-mem-aml service URL"
            )
        self.url, self._hostname = _validate_http_url(
            url,
            error_message=(
                "MR-Mem URL must be https://host or loopback/private/container http://host "
                "without embedded credentials, query, or fragment"
            ),
        )
        if not isinstance(user_id, str) or not user_id.strip():
            raise ValueError("MR-Mem requires an explicit scoped user ID")
        self.user_id = user_id.strip()
        if not isinstance(policy_profile, str) or not policy_profile.strip():
            raise ValueError("policy_profile must be a nonempty string")
        self.policy_profile = policy_profile.strip()
        if isinstance(max_items, bool) or not isinstance(max_items, int) or max_items < 1:
            raise ValueError("max_items must be an integer >= 1")
        self.max_items = max_items
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0:
            raise ValueError("timeout must be a positive number")
        self.timeout = float(timeout)
        self.token = token
        self.token_env = token_env
        self._injected_client = client
        self._sdk_client: Any | None = None
        self._fallback_client: _FallbackMrMemHttpClient | None = None
        self._truespan_mode = False

        if client is None:
            self._init_transport()

    def _resolve_token(self) -> str | None:
        if isinstance(self.token, str) and self.token.strip():
            return self.token.strip()
        if self.token_env:
            val = os.environ.get(self.token_env, "").strip()
            if val:
                return val
        fallback = os.environ.get("MR_MEM_TOKEN", "").strip()
        return fallback or None

    def _init_transport(self) -> None:
        self._fallback_client = _FallbackMrMemHttpClient(
            self.url, self._hostname, timeout=self.timeout
        )
        try:
            from mr_mem.client import MrMemClient  # type: ignore[import-not-found]
        except Exception:
            return
        sdk = MrMemClient(
            self.url,
            user_id=self.user_id,
            token=self._resolve_token(),
            token_env=self.token_env,
            policy_profile=self.policy_profile,
            timeout=self.timeout,
            bypass_local_proxy=True,
        )
        # Ensure single-label container service names also bypass host proxy.
        if _is_local_or_private_host(self._hostname) and hasattr(sdk, "_opener"):
            sdk._opener = urllib.request.build_opener(
                _NoRedirectHandler(), urllib.request.ProxyHandler({})
            )
        self._sdk_client = sdk

    def _export_page(
        self,
        *,
        period_start: str,
        period_end: str,
        offset: int,
        limit: int,
    ) -> dict[str, Any]:
        if self._injected_client is not None:
            return self._injected_client.export_memories(
                user_id=self.user_id,
                occurred_from=period_start,
                occurred_to=period_end,
                active_only=False,
                include_segments=False,
                offset=offset,
                limit=limit,
                policy_profile=self.policy_profile,
            )
        resolved_token = self._resolve_token()
        if self._sdk_client is not None:
            self._sdk_client.token = resolved_token
            return self._sdk_client.export_memories(
                user_id=self.user_id,
                occurred_from=period_start,
                occurred_to=period_end,
                active_only=False,
                include_segments=False,
                offset=offset,
                limit=limit,
                policy_profile=self.policy_profile,
            )
        assert self._fallback_client is not None
        return self._fallback_client.export_memories(
            user_id=self.user_id,
            occurred_from=period_start,
            occurred_to=period_end,
            active_only=False,
            include_segments=False,
            offset=offset,
            limit=limit,
            policy_profile=self.policy_profile,
            token=resolved_token,
        )

    def _query_truespan(
        self, period_start: str, period_end: str, domains: Any
    ) -> tuple[list[dict[str, Any]], list[str]]:
        assert self._fallback_client is not None
        token = self._resolve_token()
        try:
            tl_resp = self._fallback_client.post_json(
                "/v1/memory/export_timeline",
                {
                    "user_id": self.user_id,
                    "start_ts": f"{period_start}T00:00:00Z",
                    "end_ts": f"{period_end}T23:59:59Z",
                    "include_spans": False,
                    "include_stretches": False,
                    "include_project_tree": False,
                    "max_blocks": min(2000, max(1, self.max_items + 1)),
                },
                token=token,
            )
        except Exception as exc:  # noqa: BLE001
            return [], [f"MR-Mem export service unavailable: {exc}"]
        if not isinstance(tl_resp, dict) or not isinstance(tl_resp.get("blocks"), list):
            return [], ["MR-Mem export service unavailable: malformed timeline response"]

        records, warnings, covered_spans = _collect_truespan_blocks(
            tl_resp["blocks"], period_start, period_end, domains
        )
        self._append_truespan_warm_turns(
            records, warnings, covered_spans, period_start, period_end, domains, token
        )
        records.sort(key=lambda x: (x["occurred_at"], x["source_ref"]))
        if len(records) > self.max_items:
            records = records[: self.max_items]
            warnings.append(f"MR-Mem evidence capped at {self.max_items}; use a narrower period")
        return records, warnings

    def _append_truespan_warm_turns(
        self,
        records: list[dict[str, Any]],
        warnings: list[str],
        covered_spans: set[str],
        period_start: str,
        period_end: str,
        domains: Any,
        token: str | None,
    ) -> None:
        assert self._fallback_client is not None
        try:
            ss_resp = self._fallback_client.post_json(
                "/v1/memory/session_search",
                {
                    "user_id": self.user_id,
                    "time_from": period_start,
                    "time_to": period_end,
                    "roles": ["user"],
                    "context_turns": 0,
                    "limit": min(100, max(1, self.max_items + 1)),
                    "max_chars": 64000,
                },
                token=token,
            )
        except _HttpStatusError as exc:
            if exc.status_code in (403, 404):
                return
            warnings.append(f"MR-Mem warm span recall unavailable: {exc}")
            return
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"MR-Mem warm span recall unavailable: {exc}")
            return
        _collect_truespan_turns(
            ss_resp, records, warnings, covered_spans, period_start, period_end, domains
        )

    def query(self, period_start, period_end, domains):
        if self._injected_client is None and self._truespan_mode:
            return self._query_truespan(period_start, period_end, domains)

        records: list[dict[str, Any]] = []
        warnings: list[str] = []
        offset = 0
        capped = False

        while True:
            try:
                resp = self._export_page(
                    period_start=period_start,
                    period_end=period_end,
                    offset=offset,
                    limit=_MAX_EXPORT_LIMIT,
                )
            except Exception as exc:
                if (
                    offset == 0
                    and self._injected_client is None
                    and getattr(exc, "status_code", None) == 404
                ):
                    self._truespan_mode = True
                    return self._query_truespan(period_start, period_end, domains)
                return [], [f"MR-Mem export service unavailable: {exc}"]

            if not isinstance(resp, dict) or not isinstance(resp.get("data"), list):
                return [], ["MR-Mem export service unavailable: malformed response envelope"]

            batch = resp["data"]
            total = resp.get("total")
            if not batch:
                break

            for idx, mem in enumerate(batch):
                try:
                    if not isinstance(mem, dict):
                        raise ValueError("memory entry must be an object")
                    occurred_at = mem.get("occurred_at")
                    if not occurred_at:
                        # time_given=False -> occurred_at=None: never substitute known_at.
                        continue
                    day = calendar_date(occurred_at)
                    if not (period_start <= day <= period_end):
                        continue
                    lifecycle = mem.get("lifecycle", "")
                    status = "active" if lifecycle == "active" else "retracted"
                    raw_attributes = mem.get("attributes") or {}
                    attributes = (
                        raw_attributes
                        if isinstance(raw_attributes, dict)
                        else dict(raw_attributes)
                    )
                    tagged = attributes.get("facetide_domains", [])
                    matched = (
                        [d for d in tagged if d in domains]
                        if isinstance(tagged, list)
                        else []
                    )
                    known_at = mem.get("known_at") or None
                    if known_at:
                        calendar_date(known_at)
                    raw_text = mem.get("content", "")
                    if not isinstance(raw_text, str):
                        raise ValueError("semantic memory content is not a string")
                    memory_id = mem["memory_id"]
                    item = normalize_evidence(
                        {
                            "source_type": "mrmem",
                            "source_ref": str(memory_id),
                            "occurred_at": occurred_at,
                            "known_at": known_at,
                            "domain_ids": matched,
                            # Host-admitted semantic statement; preserve inference uncertainty.
                            "evidence_kind": "inference",
                            "resolution_status": status,
                            "change": None,
                            "summary": raw_text[:500],
                        },
                        domains,
                    )
                    records.append(item)
                except (ValueError, KeyError, TypeError, AttributeError) as exc:
                    if len(warnings) < 30:
                        warnings.append(f"MR-Mem row {offset + idx + 1}: {exc}")

            offset += len(batch)
            more_on_server = (
                isinstance(total, int) and offset < total
            ) or (not isinstance(total, int) and len(batch) == _MAX_EXPORT_LIMIT)

            if len(records) > self.max_items or (len(records) == self.max_items and more_on_server):
                capped = True
                records = records[: self.max_items]
                break
            if not more_on_server:
                break

        records.sort(key=lambda x: (x["occurred_at"], x["source_ref"]))
        if capped:
            warnings.append(
                f"MR-Mem evidence capped at {self.max_items}; use a narrower period"
            )
        return records, warnings


# Backward-compatible class alias; local directory paths are still rejected with ValueError.
MrMemAmlSource = MrMemExportSource


def _match_truespan_domains(raw_facets: Any, domains: Any) -> list[str]:
    if not isinstance(raw_facets, list):
        return []
    matched: list[str] = []
    for raw in raw_facets:
        if not isinstance(raw, str):
            continue
        tag = raw.strip().lower()
        if tag.startswith(("facetide:", "domain:")):
            tag = tag.split(":", 1)[1].strip()
        if tag in domains and tag not in matched:
            matched.append(tag)
    return matched


def _truespan_block_to_item(
    blk: dict[str, Any], period_start: str, period_end: str, domains: Any
) -> dict[str, Any] | None:
    occ_raw = blk.get("occurred_at_hint") or blk.get("timestamp")
    if not occ_raw:
        return None
    day = calendar_date(str(occ_raw))
    if not (period_start <= day <= period_end):
        return None
    known_raw = blk.get("timestamp") or None
    known_at = str(known_raw).strip() if isinstance(known_raw, str) and known_raw.strip() else None
    if known_at:
        calendar_date(known_at)
    text = blk.get("text", "")
    if not isinstance(text, str) or not text.strip():
        return None
    retracted = bool(blk.get("updated_by") or blk.get("contradicted_by"))
    return normalize_evidence(
        {
            "source_type": "mrmem",
            "source_ref": str(blk["global_id"]),
            "occurred_at": str(occ_raw),
            "known_at": known_at,
            "domain_ids": _match_truespan_domains(blk.get("facets"), domains),
            "evidence_kind": "inference",
            "resolution_status": "retracted" if retracted else "active",
            "change": None,
            "summary": text[:500],
        },
        domains,
    )


def _collect_truespan_blocks(
    blocks: list[Any], period_start: str, period_end: str, domains: Any
) -> tuple[list[dict[str, Any]], list[str], set[str]]:
    records: list[dict[str, Any]] = []
    warnings: list[str] = []
    covered_spans: set[str] = set()
    for idx, blk in enumerate(blocks):
        try:
            if not isinstance(blk, dict):
                raise ValueError("timeline block entry must be an object")
            for sid in blk.get("spans") or ():
                if isinstance(sid, str) and sid:
                    covered_spans.add(sid)
            item = _truespan_block_to_item(blk, period_start, period_end, domains)
            if item is not None:
                records.append(item)
        except (ValueError, KeyError, TypeError) as exc:
            if len(warnings) < 30:
                warnings.append(f"MR-Mem block {idx + 1}: {exc}")
    return records, warnings, covered_spans


def _truespan_turn_to_item(
    turn: dict[str, Any],
    covered_spans: set[str],
    period_start: str,
    period_end: str,
    domains: Any,
) -> dict[str, Any] | None:
    if str(turn.get("role") or "").lower() != "user":
        return None
    sids = [str(s) for s in (turn.get("span_ids") or ()) if isinstance(s, str) and s]
    if sids and all(sid in covered_spans for sid in sids):
        return None
    ts = str(turn.get("timestamp") or "").strip()
    if not ts:
        return None
    day = calendar_date(ts)
    if not (period_start <= day <= period_end):
        return None
    text = str(turn.get("text") or "").strip()
    if not text:
        return None
    ref_id = str(turn.get("msg_id") or (sids[0] if sids else "")).strip()
    if not ref_id:
        return None
    return normalize_evidence(
        {
            "source_type": "mrmem",
            "source_ref": f"span:{ref_id}",
            "occurred_at": ts,
            "known_at": ts,
            "domain_ids": [],
            "evidence_kind": "user_statement",
            "resolution_status": "active",
            "change": None,
            "summary": text[:500],
        },
        domains,
    )


def _collect_truespan_turns(
    ss_resp: Any,
    records: list[dict[str, Any]],
    warnings: list[str],
    covered_spans: set[str],
    period_start: str,
    period_end: str,
    domains: Any,
) -> None:
    if not isinstance(ss_resp, dict) or not isinstance(ss_resp.get("windows"), list):
        return
    seen_refs = {r["source_ref"] for r in records}
    for win in ss_resp["windows"]:
        if not isinstance(win, dict):
            continue
        for turn in win.get("turns") or ():
            try:
                if not isinstance(turn, dict):
                    continue
                item = _truespan_turn_to_item(
                    turn, covered_spans, period_start, period_end, domains
                )
                if item is not None and item["source_ref"] not in seen_refs:
                    seen_refs.add(item["source_ref"])
                    records.append(item)
            except (ValueError, KeyError, TypeError) as exc:
                if len(warnings) < 30:
                    warnings.append(f"MR-Mem turn: {exc}")


def _nutrition_response_text(response: Any) -> str:
    parts: list[str] = []
    for part in getattr(response, "content", None) or ():
        if getattr(part, "type", None) == "text" and isinstance(getattr(part, "text", None), str):
            parts.append(part.text)
    return "\n".join(parts)


def _is_nutrition_arg_error(text: str) -> bool:
    lowered = text.lower()
    return any(
        marker in lowered
        for marker in ("-32602", "input validation", "invalid arguments", "invalid enum", "unsupported")
    )


def _extract_nutrition_payload(response: Any) -> dict[str, Any]:
    payload = getattr(response, "structuredContent", None)
    if not payload:
        for part in getattr(response, "content", None) or ():
            if getattr(part, "type", None) == "text":
                try:
                    payload = json.loads(part.text)
                    break
                except (ValueError, TypeError):
                    pass
    if isinstance(payload, dict) and "data" in payload and isinstance(payload["data"], dict):
        payload = payload["data"]
    if not isinstance(payload, dict) or payload.get("ok") is not True:
        raise ValueError("Nutrition MCP report response contract changed")
    return payload


class NutritionMcpSource:
    """Read-only, bounded recent 7/30-day summary from Nutrition-Tracker-MCP.

    The upstream tool exposes *rolling* windows, not arbitrary past intervals.
    A report is only returned when its exact upstream coverage fits entirely
    inside the requested Facetide review window. No interpolation or invented
    missing days. Authentication is read from an explicit environment variable.
    """

    def __init__(self, url: str, member_id: str | None = None,
                 token_env: str = "FACETIDE_NUTRITION_TOKEN"):
        cleaned, _ = _validate_http_url(
            url,
            require_path="/mcp",
            error_message=(
                "Nutrition MCP URL must be https://host/mcp or "
                "loopback/private/container http://host/mcp"
            ),
        )
        self.url = cleaned
        self.member_id = member_id or None
        self.token_env = token_env

    async def _call_nutrition_query(
        self, session: Any, primary_args: dict[str, Any], legacy_args: dict[str, Any]
    ) -> Any:
        try:
            response = await session.call_tool("nutrition_query", arguments=primary_args)
        except Exception as exc:  # noqa: BLE001
            if not _is_nutrition_arg_error(str(exc)):
                raise
            return await session.call_tool("nutrition_query", arguments=legacy_args)
        if getattr(response, "isError", False) and _is_nutrition_arg_error(_nutrition_response_text(response)):
            return await session.call_tool("nutrition_query", arguments=legacy_args)
        return response

    async def _report(self, days):
        import asyncio
        from mcp import ClientSession
        from mcp.client.streamable_http import streamablehttp_client

        token = os.environ.get(self.token_env)
        if not token:
            raise ValueError(f"Missing Nutrition MCP bearer token in {self.token_env}")
        primary_args: dict[str, Any] = {"view": "summary", "period": f"{days}d"}
        legacy_args: dict[str, Any] = {"view": "report", "days": days}
        if self.member_id:
            primary_args["memberId"] = self.member_id
            legacy_args["memberId"] = self.member_id
        async with asyncio.timeout(18):
            async with streamablehttp_client(
                self.url, headers={"Authorization": f"Bearer {token}"}
            ) as (reader, writer, _):
                async with ClientSession(reader, writer) as session:
                    await session.initialize()
                    response = await self._call_nutrition_query(session, primary_args, legacy_args)
                if response.isError:
                    raise ValueError("Nutrition MCP refused report query")
                return _extract_nutrition_payload(response)

    def query(self, period_start, period_end, domains):
        import asyncio
        import concurrent.futures
        from datetime import date
        days = (date.fromisoformat(period_end) - date.fromisoformat(period_start)).days + 1
        if days <= 0:
            raise ValueError("invalid report period")
        if days > 30:
            return [], ["Nutrition MCP only supports recent 7/30-day reports, not long-range history"]
        report_days = 7 if days <= 7 else 30
        try:
            # A separate event loop avoids collision with an async MCP host.
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                report = pool.submit(lambda: asyncio.run(self._report(report_days))).result(timeout=35)
        except Exception as exc:
            return [], [f"Nutrition MCP report unavailable: {type(exc).__name__}"]
        try:
            from_date = calendar_date(report["fromDate"])
            to_date = calendar_date(report["toDate"])
            if from_date > to_date:
                raise ValueError("invalid source range")
            if from_date < period_start or to_date > period_end:
                return [], [
                    f"Nutrition report covers {from_date}..{to_date}; requested {period_start}..{period_end}. "
                    "No partial-window statistics inferred."
                ]
            details = [("nutrition", report.get("nutrition")), ("health", report.get("health"))]
            result = []
            # This is the observed reporting window, not a verified report
            # publication timestamp. Avoid fabricating a fresh known_at value
            # on every retrieval (which would invalidate semantic projections).
            now = None
            for category, values in details:
                if not isinstance(values, dict):
                    continue
                # Bounded, factual coverage and quantities only. Do not generate
                # wellness scores or treat unrecorded days as zeros.
                fields = []
                for label, value in values.items():
                    if isinstance(value, (int, float)) and not isinstance(value, bool):
                        fields.append(f"{label}: {value}")
                if not fields:
                    continue
                summary = (f"Nutrition MCP {category} {from_date}..{to_date} "
                           f"({report_days}-day rolling report): " + "; ".join(fields))
                result.append(normalize_evidence({
                    "source_type": "nutrition-mcp",
                    "source_ref": f"{category}:{self.member_id or 'single'}:{from_date}:{to_date}",
                    "occurred_at": to_date, "known_at": now,
                    "domain_ids": ["health"], "evidence_kind": "fact",
                    "resolution_status": "active", "change": None,
                    "summary": summary[:500]
                }, domains))
            return result, []
        except (ValueError, KeyError, TypeError) as exc:
            return [], [f"Nutrition report invalid: {exc}"]
