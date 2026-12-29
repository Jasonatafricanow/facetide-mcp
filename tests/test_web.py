"""Local browser API and CSRF regression tests."""
import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path

from facetide.core import LifeStore
from facetide.web import WorkbenchServer
from test_agent_handoff import payload


class WorkbenchTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.server = WorkbenchServer(("127.0.0.1", 0),
                                      LifeStore(Path(self.folder.name) / "data.sqlite3"))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop)

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)

    def request(self, method, path, payload=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        try:
            data = None if payload is None else json.dumps(payload)
            conn.request(method, path, body=data, headers=headers or {})
            reply = conn.getresponse()
            return reply.status, dict(reply.getheaders()), reply.read()
        finally:
            conn.close()

    def test_static_workbench_is_served_without_sensitive_headers(self):
        status, headers, body = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(b"facetide", body)
        self.assertIn("script-src 'self'", headers["Content-Security-Policy"])
        self.assertNotIn(self.server.token.encode(), body)
        for asset in ("/app.js", "/style.css"):
            status, _, content = self.request("GET", asset)
            self.assertEqual(status, 200)
            self.assertGreater(len(content), 1000)

    def test_host_and_mutation_csrf_guards(self):
        status, _, _ = self.request("GET", "/api/snapshot",
                                    headers={"Host": "evil.example"})
        self.assertEqual(status, 403)
        data = {
            "period_start": "2026-11-01", "period_end": "2026-11-05",
            "domain_scores": {"health": 3}, "user_confirmed": True,
        }
        headers = {"Content-Type": "application/json"}
        status, _, _ = self.request("POST", "/api/reviews", data, headers)
        self.assertEqual(status, 403)
        headers["X-Facetide-Token"] = self.server.token
        headers["Origin"] = "https://attacker.example"
        status, _, _ = self.request("POST", "/api/reviews", data, headers)
        self.assertEqual(status, 403)

    def test_full_local_review_write_then_read(self):
        boot = json.loads(self.request("GET", "/api/bootstrap")[2])
        self.assertEqual(boot["token"], self.server.token)
        headers = {"Content-Type": "application/json",
                   "X-Facetide-Token": boot["token"],
                   "Origin": f"http://127.0.0.1:{self.server.server_port}"}
        goal = {
            "title": "Restore a sustainable sleep schedule",
            "enough_condition": "Most mornings feel rested",
            "domain_ids": ["health", "leisure"],
            "user_confirmed": True,
        }
        status, _, content = self.request("POST", "/api/goals", goal, headers)
        self.assertEqual(status, 201)
        self.assertEqual(json.loads(content)["version"], 1)
        review = {
            "period_start": "2026-11-01", "period_end": "2026-11-05",
            "domain_scores": {"health": 3}, "user_confirmed": True,
            "personal_growth": "Learned where to draw boundaries",
        }
        status, _, _ = self.request("POST", "/api/reviews", review, headers)
        self.assertEqual(status, 201)
        snapshot = json.loads(self.request("GET", "/api/snapshot")[2])
        self.assertEqual(snapshot["latest_review"]["domain_scores"]["health"], 3)
        self.assertEqual(len(snapshot["goals"]), 1)
        history = json.loads(self.request("GET", "/api/history")[2])
        self.assertEqual(history["total"], 1)


    def test_agent_handoff_can_be_confirmed_by_local_workbench(self):
        domains = [
            {"domain_id": name, "coverage": "unknown", "observation": "",
             "evidence_refs": [], "direction": "unknown",
             "meaning": {"assessment": "uncertain", "basis": "unknown",
                         "why": "", "evidence_refs": []}}
            for name in ("career", "finance", "health", "family", "social",
                         "leisure", "environment")
        ]
        axes = [
            {"axis": name, "status": "unknown", "narrative": "",
             "evidence_refs": [], "basis": "unknown"}
            for name in ("personal_growth", "self_realization")
        ]
        draft = self.server.store.stage_agent_review(
            period_start="2026-11-01", period_end="2026-11-05",
            evidence=[], domains=domains, axes=axes)
        confirmation = {
            "draft_id": draft["draft_id"], "expected_hash": draft["draft_hash"],
            "domain_scores": {"health": 3}, "user_confirmed": True,
        }
        status, _, _ = self.request("POST", "/api/agent-confirm", confirmation,
                                    {"Content-Type": "application/json"})
        self.assertEqual(status, 403)
        headers = {
            "Content-Type": "application/json",
            "X-Facetide-Token": self.server.token,
            "Origin": f"http://127.0.0.1:{self.server.server_port}",
        }
        status, _, content = self.request("POST", "/api/agent-confirm", confirmation, headers)
        self.assertEqual(status, 201)
        body = json.loads(content)
        self.assertEqual(body["approved_draft_id"], draft["draft_id"])
        self.assertEqual(body["review"]["domain_scores"], {"health": 3})
        context = json.loads(self.request(
            "GET", "/api/context?start=2026-11-01&end=2026-11-05")[2])
        self.assertEqual(context["agent_handoff"]["draft"]["draft_id"], draft["draft_id"])

    def test_context_query_is_read_only(self):
        status, _, body = self.request("GET", "/api/context?start=2026-11-01&end=2026-11-05")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["evidence"], [])
        status, _, _ = self.request("GET", "/api/context?start=2026-11-06&end=2026-11-05")
        self.assertEqual(status, 400)

    def test_allowed_hosts_and_origins_env_for_container_port_mapping(self):
        import os
        from unittest import mock
        from facetide.web import build_parser

        # CLI --host defaults to FACETIDE_HOST or 127.0.0.1
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("FACETIDE_HOST", None)
            self.assertEqual(build_parser().parse_args([]).host, "127.0.0.1")
        with mock.patch.dict(os.environ, {"FACETIDE_HOST": "0.0.0.0"}):
            self.assertEqual(build_parser().parse_args([]).host, "0.0.0.0")
            self.assertEqual(build_parser().parse_args(["--host", "127.0.0.1"]).host, "127.0.0.1")

        # Configure container-style mapped loopback + explicit non-loopback host/origin + wildcard ignored
        with mock.patch.dict(os.environ, {
            "FACETIDE_ALLOWED_HOSTS": "127.0.0.1:8766, localhost:8766, facetide.lan:8766, *",
            "FACETIDE_ALLOWED_ORIGINS": "https://facetide.example/, *",
        }):
            srv = WorkbenchServer(("127.0.0.1", 0), LifeStore(Path(self.folder.name) / "allow.sqlite3"))
            th = threading.Thread(target=srv.serve_forever, daemon=True)
            th.start()
            try:
                def req(method, path, body=None, hdrs=None):
                    conn = http.client.HTTPConnection("127.0.0.1", srv.server_port, timeout=5)
                    try:
                        conn.request(method, path, body=None if body is None else json.dumps(body), headers=hdrs or {})
                        r = conn.getresponse()
                        return r.status, r.read()
                    finally:
                        conn.close()

                # Mapped loopback host -> 200; unlisted host -> 403 (wildcard '*' ignored)
                self.assertEqual(req("GET", "/api/bootstrap", hdrs={"Host": "127.0.0.1:8766"})[0], 200)
                self.assertEqual(req("GET", "/api/bootstrap", hdrs={"Host": "localhost:8766"})[0], 200)
                self.assertEqual(req("GET", "/api/bootstrap", hdrs={"Host": "facetide.lan:8766"})[0], 200)
                self.assertEqual(req("GET", "/api/bootstrap", hdrs={"Host": "evil.example:8766"})[0], 403)

                goal = {
                    "title": "Walk 30m",
                    "enough_condition": "Most days",
                    "domain_ids": ["health"],
                    "user_confirmed": True,
                }
                base_hdrs = {
                    "Host": "127.0.0.1:8766",
                    "Content-Type": "application/json",
                    "X-Facetide-Token": srv.token,
                }
                # Loopback host auto-derives Origin http://127.0.0.1:8766 -> 201
                self.assertEqual(
                    req("POST", "/api/goals", goal, {**base_hdrs, "Origin": "http://127.0.0.1:8766"})[0],
                    201,
                )
                # Explicit FACETIDE_ALLOWED_ORIGINS entry -> 201
                self.assertEqual(
                    req("POST", "/api/goals", goal, {**base_hdrs, "Origin": "https://facetide.example"})[0],
                    201,
                )
                # Non-loopback host does NOT auto-derive Origin -> 403
                self.assertEqual(
                    req("POST", "/api/goals", goal, {**base_hdrs, "Host": "facetide.lan:8766", "Origin": "http://facetide.lan:8766"})[0],
                    403,
                )
                # Unlisted Origin -> 403
                self.assertEqual(
                    req("POST", "/api/goals", goal, {**base_hdrs, "Origin": "https://evil.example"})[0],
                    403,
                )
            finally:
                srv.shutdown()
                srv.server_close()
                th.join(timeout=3)

    def test_non_loopback_bind_fails_closed_without_web_token(self):
        import io
        import os
        from contextlib import redirect_stderr
        from unittest import mock
        from facetide.web import main

        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("FACETIDE_WEB_TOKEN", None)
            with self.assertRaises(ValueError):
                WorkbenchServer(("0.0.0.0", 0), LifeStore(Path(self.folder.name) / "nonloop.sqlite3"))
            with redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as cm:
                    main(["--host", "0.0.0.0", "--no-browser"])
                self.assertEqual(cm.exception.code, 2)

    def test_web_token_protects_all_ui_and_api_routes(self):
        import os
        from unittest import mock

        token = "operator-secret-token-1234567890"
        with mock.patch.dict(os.environ, {"FACETIDE_WEB_TOKEN": token}, clear=False):
            srv = WorkbenchServer(("127.0.0.1", 0), LifeStore(Path(self.folder.name) / "auth.sqlite3"))
            th = threading.Thread(target=srv.serve_forever, daemon=True)
            th.start()
            try:
                def req(method, path, body=None, hdrs=None):
                    conn = http.client.HTTPConnection("127.0.0.1", srv.server_port, timeout=5)
                    try:
                        raw = None if body is None else json.dumps(body)
                        conn.request(method, path, body=raw, headers=hdrs or {})
                        r = conn.getresponse()
                        return r.status, dict(r.getheaders()), r.read()
                    finally:
                        conn.close()

                # Static shell ASSETS load without upfront Bearer header and never leak tokens/data
                for asset in ("/", "/index.html", "/app.js", "/style.css"):
                    status, _, asset_body = req("GET", asset)
                    self.assertEqual(status, 200, asset)
                    self.assertNotIn(srv.token.encode("utf-8"), asset_body)
                    self.assertNotIn(token.encode("utf-8"), asset_body)

                # Unauthenticated and wrong/non-ASCII bearer tokens are rejected on ALL data/API routes
                api_routes = (
                    "/api/bootstrap",
                    "/api/snapshot",
                    "/api/history",
                    "/api/context?start=2026-11-01&end=2026-11-05",
                    "/api/agent-context?start=2026-11-01&end=2026-11-05",
                    "/api/state?start=2026-11-01&end=2026-11-05",
                )
                for route in api_routes:
                    status, hdrs, _ = req("GET", route)
                    self.assertEqual(status, 401, route)
                    self.assertIn("Bearer", hdrs.get("WWW-Authenticate", ""))
                    self.assertEqual(req("GET", route, hdrs={"Authorization": "Bearer wrong"})[0], 401, route)
                    self.assertEqual(req("GET", route, hdrs={"Authorization": "Bearer café"})[0], 401, route)
                    self.assertEqual(req("GET", route, hdrs={"Authorization": "Basic dXNlcjpwYXNz"})[0], 401, route)

                goal = {
                    "title": "Walk 30m",
                    "enough_condition": "Most days",
                    "domain_ids": ["health"],
                    "user_confirmed": True,
                }
                write_hdrs = {
                    "Content-Type": "application/json",
                    "X-Facetide-Token": srv.token,
                    "Origin": f"http://127.0.0.1:{srv.server_port}",
                }
                self.assertEqual(req("POST", "/api/goals", goal, write_hdrs)[0], 401)

                # Valid operator Bearer token grants access to bootstrap, snapshot, history, and writes
                auth_hdr = {"Authorization": f"Bearer {token}"}
                status, _, boot_raw = req("GET", "/api/bootstrap", hdrs=auth_hdr)
                self.assertEqual(status, 200)
                self.assertEqual(json.loads(boot_raw)["token"], srv.token)
                self.assertEqual(req("GET", "/api/snapshot", hdrs=auth_hdr)[0], 200)
                self.assertEqual(req("GET", "/api/history", hdrs=auth_hdr)[0], 200)
                self.assertEqual(req("POST", "/api/goals", goal, {**write_hdrs, **auth_hdr})[0], 201)
            finally:
                srv.shutdown()
                srv.server_close()
                th.join(timeout=3)

            # Non-loopback bind succeeds when FACETIDE_WEB_TOKEN is configured
            nonloop = WorkbenchServer(("0.0.0.0", 0), LifeStore(Path(self.folder.name) / "nonloop_ok.sqlite3"))
            nonloop.server_close()

    def test_non_ascii_csrf_token_returns_403_cleanly(self):
        goal = {
            "title": "Walk 30m",
            "enough_condition": "Most days",
            "domain_ids": ["health"],
            "user_confirmed": True,
        }
        headers = {
            "Content-Type": "application/json",
            "X-Facetide-Token": "café",
            "Origin": f"http://127.0.0.1:{self.server.server_port}",
        }
        status, _, body = self.request("POST", "/api/goals", goal, headers)
        self.assertEqual(status, 403)
        self.assertIn(b"Invalid session token", body)


if __name__ == "__main__":
    unittest.main()


class AgentHandoffHttpTests(unittest.TestCase):
    """HTTP agent-context/agent-draft must match the compact MCP contract."""

    setUp, stop, request = WorkbenchTests.setUp, WorkbenchTests.stop, WorkbenchTests.request

    def post(self, path, payload, token=True):
        headers = {"Content-Type": "application/json"}
        if token:
            headers["X-Facetide-Token"] = self.server.token
        status, _, content = self.request("POST", path, payload, headers)
        return status, json.loads(content)

    def get(self, path):
        status, _, content = self.request("GET", path)
        return status, json.loads(content)

    def no_review_saved(self):
        self.assertEqual(self.server.store.get_history()["total"], 0)
        self.assertIsNone(self.server.store.get_snapshot()["latest_review"])

    def test_agent_context_matches_compact_mcp_context(self):
        import os
        from unittest import mock
        from facetide import server as mcp_server
        self.server.store.stage_agent_review(**payload())
        status, http_result = self.get("/api/agent-context?start=2026-11-01&end=2026-11-05&history_limit=3")
        self.assertEqual(status, 200)
        with mock.patch.dict(os.environ, {"FACETIDE_DB_PATH": str(self.server.store.path)}):
            mcp_result = mcp_server.facetide_context("2026-11-01", "2026-11-05", 3)
        self.assertEqual(http_result, json.loads(json.dumps(mcp_result, ensure_ascii=False)))
        self.assertEqual(http_result["protocol"], "facetide.agent_handoff.v1")
        self.assertIsNotNone(http_result["latest_draft"])
        for bad in ("history_limit=21", "history_limit=x", "history_limit=0&start=2026-11-05&end=2026-11-01"):
            query = bad if "start=" in bad else "start=2026-11-01&end=2026-11-05&" + bad
            self.assertEqual(self.get("/api/agent-context?" + query)[0], 400, bad)

    def test_agent_draft_stages_only_and_never_becomes_a_review(self):
        self.assertEqual(self.post("/api/agent-draft", payload(), token=False)[0], 403)
        status, staged = self.post("/api/agent-draft", payload())
        self.assertEqual(status, 201)
        self.assertEqual(staged["status"], "agent_proposal")
        self.no_review_saved()
        _, context = self.get("/api/agent-context?start=2026-11-01&end=2026-11-05")
        self.assertEqual(context["latest_draft"]["draft_hash"], staged["draft_hash"])
        self.assertIsNone(context["confirmed_review"])

    def test_agent_draft_rejects_review_fields_instead_of_saving_a_review(self):
        for extra in ({"user_confirmed": True}, {"domain_scores": {"health": 3}}):
            status, _ = self.post("/api/agent-draft", {**payload(), **extra})
            self.assertEqual(status, 400, extra)
        incomplete = payload()
        incomplete["domains"] = incomplete["domains"][:6]
        self.assertEqual(self.post("/api/agent-draft", incomplete)[0], 400)
        missing = payload()
        del missing["axes"]
        self.assertEqual(self.post("/api/agent-draft", missing)[0], 400)
        self.no_review_saved()
        _, context = self.get("/api/agent-context?start=2026-11-01&end=2026-11-05")
        self.assertIsNone(context["latest_draft"])

    def test_goal_edit_status_codes_are_typed(self):
        goal = {"title": "Sleep", "enough_condition": "Rested", "domain_ids": ["health"],
                "user_confirmed": True}
        _, created = self.post("/api/goals", goal)
        stale = {**goal, "goal_id": created["goal_id"], "expected_version": 0}
        self.assertEqual(self.post("/api/goals", {**stale, "expected_version": 2})[0], 409)
        self.assertEqual(self.post("/api/goals", {**stale, "goal_id": "g_missing", "expected_version": 1})[0], 404)
        self.assertEqual(self.post("/api/goals", {**goal, "user_confirmed": False})[0], 400)

    def test_confirm_requires_explicit_flag_and_current_hash(self):
        _, staged = self.post("/api/agent-draft", payload())
        base = {"draft_id": staged["draft_id"], "expected_hash": staged["draft_hash"],
                "domain_scores": {"health": 3}}
        self.assertEqual(self.post("/api/agent-confirm", {**base, "user_confirmed": False})[0], 400)
        self.assertEqual(self.post("/api/agent-confirm", {**base, "expected_hash": "0" * 64, "user_confirmed": True})[0], 409)
        self.assertEqual(self.post("/api/agent-confirm", {**base, "draft_id": "missing", "user_confirmed": True})[0], 404)
        self.no_review_saved()
        status, confirmed = self.post("/api/agent-confirm", {**base, "user_confirmed": True})
        self.assertEqual(status, 201)
        self.assertEqual(confirmed["review"]["domain_scores"], {"health": 3})

    def test_agent_confirm_persists_change_band_evidence_refs_and_sqlite_503(self):
        import sqlite3
        from unittest import mock

        _, staged = self.post("/api/agent-draft", payload())
        change_band = {
            "new": ["Started morning walk"],
            "stable": ["Consistent 7.5h sleep"],
            "receding": ["Late caffeine"],
        }
        evidence_refs = [{"source_type": "statebar", "source_ref": "state-1"}]
        status, confirmed = self.post(
            "/api/agent-confirm",
            {
                "draft_id": staged["draft_id"],
                "expected_hash": staged["draft_hash"],
                "domain_scores": {},
                "change_band": change_band,
                "evidence_refs": evidence_refs,
                "user_confirmed": True,
            },
        )
        self.assertEqual(status, 201)
        self.assertEqual(confirmed["review"]["change_band"], change_band)
        saved_refs = [
            {"source_type": r["source_type"], "source_ref": r["source_ref"]}
            for r in confirmed["review"]["evidence_refs"]
        ]
        self.assertEqual(saved_refs, evidence_refs)
        _, snap = self.get("/api/snapshot")
        self.assertEqual(snap["latest_review"]["change_band"], change_band)
        self.assertEqual(
            [
                {"source_type": r["source_type"], "source_ref": r["source_ref"]}
                for r in snap["latest_review"]["evidence_refs"]
            ],
            evidence_refs,
        )

        with mock.patch.object(
            self.server.store, "get_snapshot", side_effect=sqlite3.OperationalError("database is locked")
        ):
            err_status, err_body = self.get("/api/snapshot")
        self.assertEqual(err_status, 503)
        self.assertIn("unavailable", err_body["error"].lower())
