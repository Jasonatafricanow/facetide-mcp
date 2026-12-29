"""MR-Mem v0.2 HTTP export adapter contract tests (POST /v1/export/memories)."""
from __future__ import annotations

import json
import os
import tempfile
import threading
import unittest
from contextlib import asynccontextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from facetide.adapters import (
    _HEALTH_CACHE,
    CompositeSource,
    MrMemAmlSource,
    MrMemExportSource,
    NutritionMcpSource,
)
from facetide.core import LifeStore, ValidationError
from facetide.sources import JsonlSource


class _StubMrMemServer:
    """Contract-faithful local stub for MR-Mem v0.2 POST /v1/export/memories."""

    def __init__(
        self,
        memories: list[dict[str, Any]],
        *,
        expected_token: str | None = "secret-token",
        status_override: int | None = None,
        redirect_to: str | None = None,
    ) -> None:
        self.memories = list(memories)
        self.expected_token = expected_token
        self.status_override = status_override
        self.redirect_to = redirect_to
        self.requests: list[dict[str, Any]] = []
        parent = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                pass

            def _send(self, code: int, payload: dict[str, Any], headers: dict[str, str] | None = None):
                body = json.dumps(payload).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length).decode("utf-8") if length else "{}"
                body = json.loads(raw)
                parent.requests.append(
                    {
                        "path": self.path,
                        "headers": {k.lower(): v for k, v in self.headers.items()},
                        "body": body,
                    }
                )
                if parent.redirect_to:
                    self._send(302, {"error": "redirect"}, headers={"Location": parent.redirect_to})
                    return
                if parent.status_override is not None:
                    self._send(parent.status_override, {"error": "forced error"})
                    return
                if parent.expected_token is not None:
                    auth = self.headers.get("Authorization", "")
                    if auth != f"Bearer {parent.expected_token}":
                        self._send(401, {"error": "unauthorized"})
                        return
                if self.path != "/v1/export/memories":
                    self._send(404, {"error": "not found"})
                    return

                user_id = body.get("user_id")
                policy = self.headers.get("X-MRMem-Policy-Profile", "production_assistant")
                active_only = body.get("active_only", True)
                occ_from = body.get("occurred_from")
                occ_to = body.get("occurred_to")
                offset = int(body.get("offset", 0))
                limit = int(body.get("limit", 50))

                filtered = []
                for m in parent.memories:
                    if m.get("_user_id", "alice") != user_id:
                        continue
                    if policy == "production_assistant" and m.get("_forgotten"):
                        continue
                    if active_only and m.get("lifecycle") != "active":
                        continue
                    occ = m.get("occurred_at")
                    if occ_from is not None or occ_to is not None:
                        if occ is None:
                            continue
                        day = occ[:10]
                        if occ_from is not None and day < occ_from[:10]:
                            continue
                        if occ_to is not None and day > occ_to[:10]:
                            continue
                    # Strip internal test markers before returning
                    out = {k: v for k, v in m.items() if not k.startswith("_")}
                    filtered.append(out)

                filtered.sort(key=lambda item: (item["occurred_at"] is None, item["occurred_at"] or "", item["memory_id"]))
                self._send(
                    200,
                    {
                        "user_id": user_id,
                        "as_of": "2026-11-10T00:00:00+00:00",
                        "policy_profile": policy,
                        "total": len(filtered),
                        "offset": offset,
                        "limit": limit,
                        "data": filtered[offset : offset + limit],
                    },
                )

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self._server.server_port
        self.url = f"http://127.0.0.1:{self.port}"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    def close(self):
        self._server.shutdown()
        self._server.server_close()


def _mem(
    mid: str,
    *,
    user: str = "alice",
    lifecycle: str = "active",
    occurred_at: str | None = "2026-10-09T08:00:00+00:00",
    known_at: str = "2026-11-01T10:00:00+00:00",
    content: str = "I would like better sleep",
    domains: list[str] | None = None,
    forgotten: bool = False,
) -> dict[str, Any]:
    return {
        "_user_id": user,
        "_forgotten": forgotten,
        "memory_id": mid,
        "content": content,
        "lifecycle": lifecycle,
        "occurred_at": occurred_at,
        "known_at": known_at,
        "compiler_version": "v0.2",
        "attributes": {"facetide_domains": ["health", "leisure"] if domains is None else domains},
        "supports_memory_ids": [],
        "contradicts_memory_ids": [],
        "source_refs": [
            {
                "record_id": f"rec-{mid}",
                "session_id": "thread-1",
                "fingerprint": "a" * 64,
                "occurred_at": occurred_at,
                "time_given": occurred_at is not None,
            }
        ],
        "segments": [],
    }


class AdapterTests(unittest.TestCase):
    def setUp(self):
        _HEALTH_CACHE.clear()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(_HEALTH_CACHE.clear)
        self.root = Path(self.tmp.name)

    def test_scope_lifecycle_forgotten_and_time_given_contract(self):
        srv = _StubMrMemServer(
            [
                _mem("a", user="alice", lifecycle="active", occurred_at="2026-10-09T08:00:00+00:00"),
                _mem("b", user="bob", lifecycle="active", occurred_at="2026-10-09T08:00:00+00:00"),
                _mem("c", user="alice", lifecycle="invalidated", occurred_at="2026-10-12T09:00:00+00:00"),
                _mem("d", user="alice", lifecycle="active", occurred_at="2026-10-15T09:00:00+00:00", forgotten=True),
                _mem("e", user="alice", lifecycle="active", occurred_at=None),
            ],
            expected_token="tok-123",
        )
        self.addCleanup(srv.close)

        source = MrMemExportSource(srv.url, "alice", token="tok-123")
        items, warnings = source.query(
            "2026-10-01", "2026-10-31", frozenset({"health", "leisure"})
        )
        self.assertEqual(warnings, [])
        self.assertEqual([x["source_ref"] for x in items], ["a", "c"])
        self.assertEqual(items[0]["known_at"], "2026-11-01T10:00:00+00:00")
        self.assertEqual(items[0]["domain_ids"], ["health", "leisure"])
        self.assertEqual(items[0]["evidence_kind"], "inference")
        self.assertEqual(items[0]["resolution_status"], "active")
        self.assertEqual(items[1]["resolution_status"], "retracted")
        # Verify wire headers & request body
        self.assertEqual(len(srv.requests), 1)
        req = srv.requests[0]
        self.assertEqual(req["headers"].get("x-mrmem-policy-profile"), "production_assistant")
        self.assertEqual(req["headers"].get("authorization"), "Bearer tok-123")
        self.assertEqual(req["body"]["active_only"], False)
        self.assertEqual(req["body"]["include_segments"], False)
        self.assertEqual(req["body"]["occurred_from"], "2026-10-01")
        self.assertEqual(req["body"]["occurred_to"], "2026-10-31")
        self.assertEqual(req["body"]["limit"], 200)

    def test_pagination_across_more_than_200_memories_and_cap(self):
        # 250 memories across two pages (200 + 50)
        mems = [
            _mem(f"m-{i:04d}", occurred_at=f"2026-10-{(i % 28) + 1:02d}T12:00:00+00:00")
            for i in range(250)
        ]
        srv = _StubMrMemServer(mems, expected_token="tok-page")
        self.addCleanup(srv.close)

        with patch.dict(os.environ, {"FACETIDE_MRMEM_TOKEN": "", "MR_MEM_TOKEN": "tok-page"}):
            source = MrMemExportSource(srv.url, "alice")
            items, warnings = source.query("2026-10-01", "2026-10-31", frozenset({"health"}))
        self.assertEqual(len(items), 250)
        self.assertEqual(warnings, [])
        self.assertEqual([r["body"]["offset"] for r in srv.requests], [0, 200])

        # Verify max_items cap stops paging and appends warning
        srv.requests.clear()
        capped_src = MrMemExportSource(srv.url, "alice", token="tok-page", max_items=210)
        capped_items, capped_warnings = capped_src.query(
            "2026-10-01", "2026-10-31", frozenset({"health"})
        )
        self.assertEqual(len(capped_items), 210)
        self.assertTrue(
            any("MR-Mem evidence capped at 210; use a narrower period" in w for w in capped_warnings)
        )

    def test_injected_client_defensive_null_occurred_at_filtering(self):
        class FakeClient:
            def __init__(self):
                self.calls = []

            def export_memories(self, **kwargs):
                self.calls.append(kwargs)
                return {
                    "user_id": kwargs["user_id"],
                    "total": 3,
                    "offset": 0,
                    "limit": kwargs["limit"],
                    "data": [
                        _mem("no-time", occurred_at=None),
                        _mem("out-of-range", occurred_at="2026-09-25T10:00:00+00:00"),
                        _mem("good", occurred_at="2026-10-10T10:00:00+00:00", lifecycle="superseded"),
                    ],
                }

        fake = FakeClient()
        source = MrMemExportSource("https://mrmem.example.com", "alice", client=fake)
        items, warnings = source.query("2026-10-01", "2026-10-31", frozenset({"health"}))
        self.assertEqual(warnings, [])
        self.assertEqual([x["source_ref"] for x in items], ["good"])
        self.assertEqual(items[0]["resolution_status"], "superseded")
        self.assertEqual(len(fake.calls), 1)
        self.assertEqual(fake.calls[0]["policy_profile"], "production_assistant")

    def test_auth_failure_and_503_degrade_gracefully_in_composite(self):
        # Write a valid JSONL observation to prove CompositeSource still returns other sources
        jsonl_path = self.root / "obs.jsonl"
        jsonl_path.write_text(
            json.dumps(
                {
                    "source_type": "journal",
                    "source_ref": "j-1",
                    "occurred_at": "2026-10-10",
                    "domain_ids": ["health"],
                    "evidence_kind": "user_statement",
                    "resolution_status": "active",
                    "summary": "Walked 40 minutes in the park",
                }
            )
            + "\n",
            encoding="utf-8",
        )

        # 401 unauthorized
        srv_401 = _StubMrMemServer([_mem("a")], expected_token="correct-token")
        self.addCleanup(srv_401.close)
        comp_401 = CompositeSource(
            [
                MrMemExportSource(srv_401.url, "alice", token="wrong-token"),
                JsonlSource(jsonl_path),
            ]
        )
        items_401, warnings_401 = comp_401.query("2026-10-01", "2026-10-31", frozenset({"health"}))
        self.assertEqual([x["source_ref"] for x in items_401], ["j-1"])
        self.assertTrue(any("MR-Mem export service unavailable" in w for w in warnings_401))

        # 503 service unavailable
        srv_503 = _StubMrMemServer([], status_override=503)
        self.addCleanup(srv_503.close)
        comp_503 = CompositeSource(
            [
                MrMemExportSource(srv_503.url, "alice", token="tok"),
                JsonlSource(jsonl_path),
            ]
        )
        items_503, warnings_503 = comp_503.query("2026-10-01", "2026-10-31", frozenset({"health"}))
        self.assertEqual([x["source_ref"] for x in items_503], ["j-1"])
        self.assertTrue(any("MR-Mem export service unavailable" in w for w in warnings_503))

        # Redirects forbidden
        srv_redir = _StubMrMemServer([], redirect_to="http://127.0.0.1:9999/steal")
        self.addCleanup(srv_redir.close)
        items_redir, warnings_redir = MrMemExportSource(srv_redir.url, "alice", token="tok").query(
            "2026-10-01", "2026-10-31", frozenset({"health"})
        )
        self.assertEqual(items_redir, [])
        self.assertTrue(any("MR-Mem export service unavailable" in w for w in warnings_redir))

    def test_retired_sqlite_path_and_url_validation(self):
        # Local directory paths rejected on both MrMemExportSource and alias MrMemAmlSource
        for bad_target in (self.root, str(self.root), "/var/lib/mrmem"):
            with self.subTest(target=bad_target):
                with self.assertRaisesRegex(ValueError, "Direct MR-Mem SQLite directory access is retired"):
                    MrMemAmlSource(bad_target, "alice")

        # Public plaintext HTTP, credentials, query, fragment strictly rejected
        for bad_url in (
            "http://example.com:8765",
            "http://8.8.8.8:8765",
            "https://user:pass@mrmem.example.com",
            "https://mrmem.example.com?foo=bar",
            "https://mrmem.example.com#frag",
            "http://2130706433:8765",
        ):
            with self.subTest(url=bad_url), self.assertRaises(ValueError):
                MrMemExportSource(bad_url, "alice")

        # Loopback, RFC1918 private, .local, container service names, and HTTPS allowed
        for good_url in (
            "http://127.0.0.1:8765",
            "http://localhost:8765",
            "http://[::1]:8765",
            "http://10.0.0.15:8765",
            "http://172.18.0.4:8765",
            "http://192.168.1.50:8765",
            "http://mrmem.local:8765",
            "http://mr-mem-aml:8765",
            "https://mrmem.example.com",
        ):
            with self.subTest(url=good_url):
                src = MrMemExportSource(good_url, "alice")
                self.assertEqual(src.user_id, "alice")

    def test_core_env_rejects_mrmem_dir_and_partial_config(self):
        db_path = self.root / "facetide.sqlite3"
        with patch.dict(
            os.environ,
            {
                "FACETIDE_MRMEM_DIR": "/tmp/legacy-mrmem",
                "FACETIDE_MRMEM_URL": "",
                "FACETIDE_MRMEM_USER_ID": "",
                "FACETIDE_NUTRITION_MCP_URL": "",
                "FACETIDE_EVIDENCE_FILE": "",
                "FACETIDE_BRIDGE_ALLOWED_SOURCES": "",
            },
        ):
            with self.assertRaisesRegex(ValidationError, "FACETIDE_MRMEM_DIR direct SQLite mode has been removed"):
                LifeStore(db_path)

        with patch.dict(
            os.environ,
            {
                "FACETIDE_MRMEM_DIR": "",
                "FACETIDE_MRMEM_URL": "http://127.0.0.1:8765",
                "FACETIDE_MRMEM_USER_ID": "",
                "FACETIDE_NUTRITION_MCP_URL": "",
                "FACETIDE_EVIDENCE_FILE": "",
                "FACETIDE_BRIDGE_ALLOWED_SOURCES": "",
            },
        ):
            with self.assertRaisesRegex(
                ValidationError, "MR-Mem integration requires both FACETIDE_MRMEM_URL and FACETIDE_MRMEM_USER_ID"
            ):
                LifeStore(db_path)

        with patch.dict(
            os.environ,
            {
                "FACETIDE_MRMEM_DIR": "",
                "FACETIDE_MRMEM_URL": "http://mr-mem-aml:8765",
                "FACETIDE_MRMEM_USER_ID": "alice",
                "FACETIDE_MRMEM_TOKEN": "tok-env",
                "FACETIDE_NUTRITION_MCP_URL": "",
                "FACETIDE_EVIDENCE_FILE": "",
                "FACETIDE_BRIDGE_ALLOWED_SOURCES": "",
            },
        ):
            store = LifeStore(db_path)
            self.assertIsInstance(store.source, CompositeSource)
            self.assertIsInstance(store.source.sources[0], MrMemExportSource)

    def test_nutrition_mcp_primary_everyday_summary_contract(self):
        report_7d = {
            "data": {
                "ok": True,
                "fromDate": "2026-10-01",
                "toDate": "2026-10-07",
                "nutrition": {"avgCalories": 1950, "daysLogged": 6},
                "health": {"latestWeightKg": 64.5},
            }
        }
        report_30d = {
            "ok": True,
            "fromDate": "2026-10-01",
            "toDate": "2026-10-30",
            "nutrition": {"avgCalories": 2010},
        }
        outcomes = [
            _mcp_result(report_7d, structured=True),
            _mcp_result(report_30d, structured=False),
        ]
        rec, fake_http, fake_sess = _patch_nutrition_mcp(outcomes)
        with (
            patch.dict(os.environ, {"FACETIDE_NUTRITION_TOKEN": "nutri-tok"}),
            patch("mcp.client.streamable_http.streamablehttp_client", fake_http),
            patch("mcp.ClientSession", fake_sess),
        ):
            src = NutritionMcpSource("http://nutrition-mcp:3000/mcp", member_id="alice")
            items_7, warn_7 = src.query("2026-10-01", "2026-10-07", frozenset({"health"}))
            items_30, warn_30 = src.query("2026-10-01", "2026-10-30", frozenset({"health"}))

        self.assertEqual(warn_7, [])
        self.assertEqual(warn_30, [])
        self.assertEqual(rec["url"], "http://nutrition-mcp:3000/mcp")
        self.assertEqual(rec["headers"], {"Authorization": "Bearer nutri-tok"})
        self.assertEqual(
            rec["calls"],
            [
                ("nutrition_query", {"view": "summary", "period": "7d", "memberId": "alice"}),
                ("nutrition_query", {"view": "summary", "period": "30d", "memberId": "alice"}),
            ],
        )
        self.assertEqual(
            [x["source_ref"] for x in items_7],
            ["nutrition:alice:2026-10-01:2026-10-07", "health:alice:2026-10-01:2026-10-07"],
        )
        self.assertEqual([x["source_ref"] for x in items_30], ["nutrition:alice:2026-10-01:2026-10-30"])

    def test_nutrition_mcp_legacy_compact_fallback_on_32602(self):
        legacy_payload = {
            "ok": True,
            "fromDate": "2026-10-01",
            "toDate": "2026-10-07",
            "nutrition": {"avgCalories": 1880},
        }
        # Mode 1: MCP tool error result (isError=True with -32602 validation text)
        outcomes_1 = [
            _mcp_result(
                text="MCP error -32602: Input validation error: Invalid arguments for tool nutrition_query",
                is_error=True,
            ),
            _mcp_result(legacy_payload),
        ]
        rec_1, fake_http_1, fake_sess_1 = _patch_nutrition_mcp(outcomes_1)
        with (
            patch.dict(os.environ, {"FACETIDE_NUTRITION_TOKEN": "nutri-tok"}),
            patch("mcp.client.streamable_http.streamablehttp_client", fake_http_1),
            patch("mcp.ClientSession", fake_sess_1),
        ):
            src_1 = NutritionMcpSource("http://nutrition-mcp:3000/mcp", member_id="bob")
            items_1, warn_1 = src_1.query("2026-10-01", "2026-10-07", frozenset({"health"}))

        self.assertEqual(warn_1, [])
        self.assertEqual(len(items_1), 1)
        self.assertEqual(
            rec_1["calls"],
            [
                ("nutrition_query", {"view": "summary", "period": "7d", "memberId": "bob"}),
                ("nutrition_query", {"view": "report", "days": 7, "memberId": "bob"}),
            ],
        )

        # Mode 2: Raised JSON-RPC -32602 exception from client session without memberId
        outcomes_2 = [
            RuntimeError("MCP error -32602: Invalid enum value for view"),
            _mcp_result(legacy_payload),
        ]
        rec_2, fake_http_2, fake_sess_2 = _patch_nutrition_mcp(outcomes_2)
        with (
            patch.dict(os.environ, {"FACETIDE_NUTRITION_TOKEN": "nutri-tok"}),
            patch("mcp.client.streamable_http.streamablehttp_client", fake_http_2),
            patch("mcp.ClientSession", fake_sess_2),
        ):
            src_2 = NutritionMcpSource("http://nutrition-mcp:3000/mcp")
            items_2, warn_2 = src_2.query("2026-10-01", "2026-10-07", frozenset({"health"}))

        self.assertEqual(warn_2, [])
        self.assertEqual([x["source_ref"] for x in items_2], ["nutrition:single:2026-10-01:2026-10-07"])
        self.assertEqual(
            rec_2["calls"],
            [
                ("nutrition_query", {"view": "summary", "period": "7d"}),
                ("nutrition_query", {"view": "report", "days": 7}),
            ],
        )

    def test_nutrition_mcp_non_schema_error_does_not_retry_legacy(self):
        outcomes = [_mcp_result(text="Permission denied for member scope", is_error=True)]
        rec, fake_http, fake_sess = _patch_nutrition_mcp(outcomes)
        with (
            patch.dict(os.environ, {"FACETIDE_NUTRITION_TOKEN": "nutri-tok"}),
            patch("mcp.client.streamable_http.streamablehttp_client", fake_http),
            patch("mcp.ClientSession", fake_sess),
        ):
            src = NutritionMcpSource("http://nutrition-mcp:3000/mcp", member_id="alice")
            items, warnings = src.query("2026-10-01", "2026-10-07", frozenset({"health"}))

        self.assertEqual(items, [])
        self.assertEqual(len(rec["calls"]), 1)
        self.assertTrue(any("Nutrition MCP report unavailable" in w for w in warnings))

    def test_truespan_v41_export_timeline_and_warm_session_fallback_on_404(self):
        srv = _StubTrueSpanServer(expected_token="ts-secret")
        self.addCleanup(srv.close)

        src = MrMemExportSource(srv.url, "alice", token="ts-secret")
        items, warnings = src.query(
            "2026-10-01", "2026-10-31", frozenset({"health", "leisure"})
        )
        self.assertEqual(warnings, [])
        self.assertEqual([x["source_ref"] for x in items], ["N1", "N2", "span:M3"])
        by_ref = {x["source_ref"]: x for x in items}
        # N1 was updated via updated_by -> superseded; N2 active with facets
        self.assertEqual(by_ref["N1"]["resolution_status"], "superseded")
        self.assertEqual(by_ref["N2"]["resolution_status"], "active")
        self.assertEqual(by_ref["N2"]["domain_ids"], ["health", "leisure"])
        self.assertEqual(by_ref["N2"]["evidence_kind"], "inference")
        # M1/M2 were covered by N1/N2 spans (not duplicated); M3 is warm uncompiled user turn
        self.assertEqual(by_ref["span:M3"]["evidence_kind"], "user_statement")
        self.assertEqual(by_ref["span:M3"]["resolution_status"], "active")
        # First query probed /v1/export/memories (404) then switched to TrueSpan routes
        self.assertEqual(
            srv.paths,
            ["/v1/export/memories", "/v1/memory/export_timeline", "/v1/memory/session_search"],
        )
        # Second query uses cached _truespan_mode without re-hitting /v1/export/memories
        srv.paths.clear()
        items_2, warnings_2 = src.query(
            "2026-10-01", "2026-10-31", frozenset({"health", "leisure"})
        )
        self.assertEqual(warnings_2, [])
        self.assertEqual(len(items_2), 3)
        self.assertEqual(
            srv.paths,
            ["/v1/memory/export_timeline", "/v1/memory/session_search"],
        )

    def test_truespan_health_cache_isolation_timezone_and_ceilings(self):
        state: dict[str, Any] = {
            "isolation": "shared",
            "truncated_tl": False,
            "truncated_ss": False,
            "paths": [],
            "bodies": {},
        }

        class HealthTrueSpanHandler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                pass

            def _send(self, code: int, payload: dict[str, Any]) -> None:
                raw = json.dumps(payload).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                state["paths"].append(("GET", self.path))
                if self.path == "/health":
                    return self._send(
                        200,
                        {
                            "ok": True,
                            "engine_mode": "truespan_v41",
                            "tenant_isolation": state["isolation"],
                        },
                    )
                return self._send(404, {"error": "not found"})

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
                state["paths"].append(("POST", self.path))
                state["bodies"][self.path] = body
                if self.path == "/v1/memory/export_timeline":
                    return self._send(
                        200,
                        {
                            "engine_mode": "truespan_v41",
                            "tenant_isolation": state["isolation"],
                            "user_id": "alice",
                            "truncated": state["truncated_tl"],
                            "blocks": [
                                # 02:30+08:00 on Dec 24 stored as Dec 23 18:30Z
                                {
                                    "global_id": "N_EARLY",
                                    "user_id": "alice",
                                    "text": "Late-night reflection at 02:30 Beijing time",
                                    "timestamp": "2026-12-23T18:30:00Z",
                                    "facets": ["health"],
                                    "spans": ["S1"],
                                    "updated_by": [],
                                    "contradicted_by": ["N_CONFLICT"],
                                },
                                # 09:00+08:00 (=01:00Z) must sort BEFORE 02:00Z
                                {
                                    "global_id": "N_PLUS8",
                                    "user_id": "alice",
                                    "text": "Morning tea at 09:00+08:00",
                                    "timestamp": "2026-12-24T09:00:00+08:00",
                                    "facets": ["leisure"],
                                    "spans": ["S2"],
                                    "updated_by": ["N_CONFLICT"],
                                    "contradicted_by": [],
                                },
                                {
                                    "global_id": "N_CONFLICT",
                                    "user_id": "alice",
                                    "text": "10:00 Beijing time (02:00Z) updated block",
                                    "timestamp": "2026-12-24T02:00:00Z",
                                    "facets": ["health"],
                                    "spans": ["S3"],
                                    "updated_by": [],
                                    "contradicted_by": ["N_EARLY"],
                                },
                                {
                                    "global_id": "N_CROSS_USER",
                                    "user_id": "bob",
                                    "text": "Bob secret block",
                                    "timestamp": "2026-12-24T03:00:00Z",
                                    "facets": ["health"],
                                    "spans": ["SBOB"],
                                },
                            ],
                        },
                    )
                if self.path == "/v1/memory/session_search":
                    return self._send(
                        200,
                        {
                            "engine_mode": "truespan_v41",
                            "user_id": "alice",
                            "truncated": state["truncated_ss"],
                            "windows": [
                                {
                                    "session_id": "w_bob",
                                    "user_id": "bob",
                                    "turns": [
                                        {
                                            "msg_id": "MBOB",
                                            "role": "user",
                                            "timestamp": "2026-12-24T03:00:00Z",
                                            "text": "Bob secret turn",
                                            "span_ids": ["SBOB"],
                                        }
                                    ],
                                },
                                {
                                    "session_id": "w_alice",
                                    "user_id": "alice",
                                    "turns": [
                                        {
                                            "msg_id": "M_WARM",
                                            "user_id": "alice",
                                            "role": "user",
                                            "timestamp": "2026-12-23T17:00:00Z",
                                            "text": "01:00+08:00 warm user turn on Dec 24",
                                            "span_ids": ["S_WARM"],
                                        }
                                    ],
                                },
                            ],
                        },
                    )
                return self._send(404, {"error": "not found"})

        httpd = ThreadingHTTPServer(("127.0.0.1", 0), HealthTrueSpanHandler)
        th = threading.Thread(target=httpd.serve_forever, daemon=True)
        th.start()
        self.addCleanup(lambda: (httpd.shutdown(), httpd.server_close()))
        url = f"http://127.0.0.1:{httpd.server_port}"

        # 1. Shared tenant_isolation fails closed without hitting /v1/export/memories or leaking data
        src_shared = MrMemExportSource(url, "alice", token="tok")
        items_sh, warn_sh = src_shared.query("2026-12-24", "2026-12-24", frozenset({"health", "leisure"}))
        self.assertEqual(items_sh, [])
        self.assertTrue(any("tenant_isolation" in w for w in warn_sh))
        self.assertNotIn(("POST", "/v1/export/memories"), state["paths"])

        # 2. Switch to per_user + Asia/Shanghai timezone + truncation warnings
        _HEALTH_CACHE.clear()
        state["paths"].clear()
        state["isolation"] = "per_user"
        state["truncated_tl"] = True
        state["truncated_ss"] = True
        with patch.dict(os.environ, {"FACETIDE_TIMEZONE": "Asia/Shanghai"}):
            src_1 = MrMemExportSource(url, "alice", token="tok")
            items_1, warn_1 = src_1.query("2026-12-24", "2026-12-24", frozenset({"health", "leisure"}))
            # Fresh instance reuses _HEALTH_CACHE without another GET /health or 404 probe
            state["paths"].clear()
            src_2 = MrMemExportSource(url, "alice", token="tok")
            items_2, _ = src_2.query("2026-12-24", "2026-12-24", frozenset({"health", "leisure"}))

        self.assertEqual(len(items_1), 4)
        self.assertEqual(len(items_2), 4)
        # Second instance went straight to export_timeline + session_search (zero /health or /v1/export/memories)
        self.assertEqual(
            state["paths"],
            [("POST", "/v1/memory/export_timeline"), ("POST", "/v1/memory/session_search")],
        )
        # Exact UTC bounds for 2026-12-24 in Asia/Shanghai (+08:00)
        self.assertEqual(state["bodies"]["/v1/memory/export_timeline"]["start_ts"], "2026-12-23T16:00:00Z")
        self.assertEqual(state["bodies"]["/v1/memory/export_timeline"]["end_ts"], "2026-12-24T15:59:59.999999Z")
        self.assertEqual(state["bodies"]["/v1/memory/session_search"]["time_from"], "2026-12-23T16:00:00Z")
        self.assertEqual(state["bodies"]["/v1/memory/session_search"]["time_to"], "2026-12-24T15:59:59.999999Z")
        # Chronological UTC order: 17:00Z -> 18:30Z -> 09:00+08 (=01:00Z) -> 02:00Z
        self.assertEqual(
            [x["source_ref"] for x in items_1],
            ["span:M_WARM", "N_EARLY", "N_PLUS8", "N_CONFLICT"],
        )
        by_ref = {x["source_ref"]: x for x in items_1}
        # contradicted_by stays active; updated_by becomes superseded; Bob's records never appear
        self.assertEqual(by_ref["N_EARLY"]["resolution_status"], "active")
        self.assertEqual(by_ref["N_CONFLICT"]["resolution_status"], "active")
        self.assertEqual(by_ref["N_PLUS8"]["resolution_status"], "superseded")
        self.assertNotIn("N_CROSS_USER", by_ref)
        self.assertNotIn("span:MBOB", by_ref)
        self.assertTrue(any("2000-block export ceiling" in w for w in warn_1))
        self.assertTrue(any("100-window limit" in w for w in warn_1))


class _StubTrueSpanServer:
    """Stub for MR-Mem @ 3ace544 TrueSpan HTTP server (404 on retired /v1/export/memories)."""

    def __init__(self, *, expected_token: str = "ts-secret") -> None:
        self.expected_token = expected_token
        self.paths: list[str] = []
        parent = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                pass

            def _send(self, code: int, payload: dict[str, Any]) -> None:
                raw = json.dumps(payload).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                _ = self.rfile.read(length) if length else b"{}"
                parent.paths.append(self.path)
                if self.headers.get("Authorization") != f"Bearer {parent.expected_token}":
                    return self._send(401, {"error": "unauthorized"})
                if self.path == "/v1/export/memories":
                    return self._send(404, {"error": "not found"})
                if self.path == "/v1/memory/export_timeline":
                    return self._send(
                        200,
                        {
                            "engine_mode": "truespan_v41",
                            "user_id": "alice",
                            "blocks": [
                                {
                                    "global_id": "N1",
                                    "text": "Earlier irregular sleep pattern",
                                    "timestamp": "2026-10-05T08:00:00Z",
                                    "occurred_at_hint": "2026-10-05",
                                    "facets": ["health"],
                                    "spans": ["M1.1"],
                                    "updated_by": ["N2"],
                                    "contradicted_by": [],
                                },
                                {
                                    "global_id": "N2",
                                    "text": "Consistent 11:30pm sleep and afternoon walk",
                                    "timestamp": "2026-10-12T08:00:00Z",
                                    "occurred_at_hint": "2026-10-12",
                                    "facets": ["facetide:health", "domain:leisure"],
                                    "spans": ["M2.1"],
                                    "updated_by": [],
                                    "contradicted_by": [],
                                },
                            ],
                        },
                    )
                if self.path == "/v1/memory/session_search":
                    return self._send(
                        200,
                        {
                            "engine_mode": "truespan_v41",
                            "windows": [
                                {
                                    "session_id": "s1",
                                    "turns": [
                                        {
                                            "msg_id": "M2",
                                            "role": "user",
                                            "timestamp": "2026-10-12T08:00:00Z",
                                            "text": "Already compiled into N2",
                                            "span_ids": ["M2.1"],
                                        },
                                        {
                                            "msg_id": "M3",
                                            "role": "user",
                                            "timestamp": "2026-10-18T09:30:00Z",
                                            "text": "Uncompiled warm dialogue about weekend rest",
                                            "span_ids": ["M3.1"],
                                        },
                                    ],
                                }
                            ],
                        },
                    )
                return self._send(404, {"error": "not found"})

        self._srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._srv.server_port}"
        self._th = threading.Thread(target=self._srv.serve_forever, daemon=True)
        self._th.start()

    def close(self) -> None:
        self._srv.shutdown()
        self._srv.server_close()


def _mcp_result(
    payload: dict[str, Any] | None = None,
    *,
    text: str | None = None,
    is_error: bool = False,
    structured: bool = False,
) -> Any:
    raw = text if text is not None else json.dumps(payload or {})
    content = [SimpleNamespace(type="text", text=raw)]
    return SimpleNamespace(
        isError=is_error,
        content=content,
        structuredContent=(payload if structured else None),
    )


def _patch_nutrition_mcp(outcomes: list[Any]):
    recorded: dict[str, Any] = {"headers": None, "url": None, "calls": []}

    @asynccontextmanager
    async def fake_transport(url: str, headers: dict[str, str] | None = None):
        recorded["url"] = url
        recorded["headers"] = headers
        yield ("reader", "writer", None)

    class FakeSession:
        def __init__(self, reader: Any, writer: Any) -> None:
            self.reader = reader
            self.writer = writer

        async def __aenter__(self) -> FakeSession:
            return self

        async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
            return False

        async def initialize(self) -> None:
            return None

        async def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
            recorded["calls"].append((name, dict(arguments)))
            nxt = outcomes.pop(0)
            if isinstance(nxt, BaseException):
                raise nxt
            return nxt

    return recorded, fake_transport, FakeSession


if __name__ == "__main__":
    unittest.main()
