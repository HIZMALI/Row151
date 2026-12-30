"""Offline release checks using only a controlled read-only transport."""
from dataclasses import replace
import json

import httpx
import pytest

from row151 import suite, web
from row151.box import CourseReader, Gateway
from row151.sources import PublicCache


class PracticeSource:
    """A minimal folder tree and a fixed, fictional file. Never opens a socket."""

    def __init__(self, raw):
        self.raw = raw
        self.clock = 0
        self.mode = "ok"
        self.requests = []
        self.root_reads = 0
        self.cache = PublicCache(self, ttl=120, clock=lambda: self.clock)

    def read(self):
        reader = CourseReader(Gateway("https://example.invalid", "/2.0", None),
                              "3", transport=httpx.MockTransport(self.respond))
        return reader.read()

    def respond(self, request):
        assert request.method == "GET" and request.url.host == "example.invalid"
        assert not {"authorization", "cookie", "x-visitor", "x-forwarded-for"} & set(request.headers)
        self.requests.append(request.method)
        folder = request.url.path.split("/")[-2]
        if folder == "0":
            self.root_reads += 1
            if self.mode == "timeout":
                raise httpx.ReadTimeout("discard this message")
            if isinstance(self.mode, int):
                return httpx.Response(self.mode, content=b"discard this message",
                                      headers={"Location": "https://elsewhere.invalid/"})
        if folder == "3":
            body = {
                "corrupt": b"discard this message",
                "whitespace": self.raw + b" ",
                "unapproved": self.raw.replace(b"52", b"51"),
            }.get(self.mode, self.raw)
            return httpx.Response(200, content=body)
        name = ("Row151", "Input", "course-pack.json")[int(folder)]
        item = dict(id=str(int(folder)+1), name=name, parent={"id": folder},
                    type="file" if folder == "2" else "folder")
        if self.mode == "replaced" and folder == "2":
            item["id"] = "4"
        return httpx.Response(200, json={"total_count": 1, "entries": [item]})

    def observe(self, mode, elapsed):
        self.clock += elapsed
        self.mode = mode
        count = len(self.requests)
        snap = self.cache.get()
        return snap, len(self.requests) - count


def recovery_sequence(raw):
    source = PracticeSource(raw)
    checks = []
    first, count = source.observe("ok", 0)
    assert first.status == "fresh" and count == 4
    for mode, elapsed, status, requests in [
        ("ok", 1, "cached", 0), (500, 120, "stale", 2),
        ("ok", 1, "stale", 0), ("ok", 20, "fresh", 4),
        ("corrupt", 121, "stale", 4), ("ok", 21, "fresh", 4),
    ]:
        snap, count = source.observe(mode, elapsed)
        assert (snap.status, count) == (status, requests)
        assert snap.pack == first.pack
        if status == "fresh":
            first = snap
        else:
            assert snap.pack is first.pack and snap.verified_at == first.verified_at
        checks.append(dict(mode=mode, elapsed_seconds=elapsed, status=status,
                           requests=count, verified_at=snap.verified_at))
    cold = PracticeSource(raw)
    cold_steps = []
    for mode, elapsed, status, requests in [
        ("timeout", 0, "fallback", 2), ("ok", 5, "fallback", 0), ("ok", 16, "fresh", 4)
    ]:
        snap, count = cold.observe(mode, elapsed)
        assert (snap.status, count) == (status, requests)
        assert snap.pack == first.pack
        cold_steps.append(dict(mode=mode, elapsed_seconds=elapsed, status=status, requests=count))
    return dict(initial="fresh", warm=checks, empty_cache=cold_steps)


def test_local_outage_and_recovery(raw, monkeypatch):
    recovery_sequence(raw)
    source = PracticeSource(raw)
    monkeypatch.setattr("row151.sources.now", lambda: str(source.clock))
    first, _ = source.observe("ok", 0)
    stale, _ = source.observe(500, 121)
    new, _ = source.observe("ok", 21)
    assert first.verified_at == stale.verified_at != new.verified_at


@pytest.mark.parametrize("mode, attempts", [(401, 1), (403, 1), (302, 1), (500, 2),
                                            ("timeout", 2), ("replaced", 3), ("corrupt", 4),
                                            ("whitespace", 4), ("unapproved", 4)])
def test_reject_provider_response(raw, mode, attempts):
    source = PracticeSource(raw)
    snap, count = source.observe(mode, 0)
    assert snap.status == "fallback" and count == attempts
    assert snap.pack is source.cache.local.pack and not source.cache.latest


@pytest.mark.anyio
async def test_source_transitions_and_header_isolation(raw):
    source = PracticeSource(raw)
    source.mode = 500
    app = web.create_app(source.cache)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                 base_url="http://localhost", headers={"X-Visitor": "private-example",
                                 "Cookie": "test=example", "Authorization": "test",
                                 "X-Forwarded-For": "192.0.2.1"}) as client:
        old = (await client.get("/api/test-set")).json()
        assert old["source"]["status"] == "fallback"
        source.clock, source.mode = 21, "ok"
        fresh = (await client.get("/api/test-set")).json()
        assert fresh["source"]["status"] == "fresh" and old["plan"] != fresh["plan"]
        total = len(source.requests)
        for url in ("/api/test-set", "/api/test-set/download"):
            assert (await client.post(url, json=dict(plan=old["plan"], mask="111"))).status_code == 409
            assert (await client.post(url, json=dict(plan=fresh["plan"], mask="111"))).status_code == 200
        for request in (await client.get("/api/roster/preview"),
                        await client.post("/api/search", json={"case":"roster"}),
                        await client.get("/api/roster/proof.sql")):
            assert request.status_code == 200
            for marker in ("private-example", "discard this message", "192.0.2.1", "test=example"):
                assert marker not in request.text and marker not in str(request.headers)
        assert len(source.requests) == total
        source.mode, source.clock = "corrupt", 142
        stale = (await client.get("/api/roster/preview")).json()
        assert stale["source"]["status"] == "stale"
        assert stale["source"]["verified_at"] == fresh["source"]["verified_at"]
        assert "discard this message" not in json.dumps(stale)
        response = await client.post("/api/test-set/download", json=dict(plan=fresh["plan"],mask="111"))
        assert response.status_code == 409
        for action in ("approve", "audit", "export", "upload", "sync", "recheck"):
            assert (await client.post("/api/" + action, json={})).status_code in (404, 405)


def test_rounds_count_actual_trials(pack):
    plan = suite.plan_set(pack)
    result, sql = suite.evaluate(plan, "110")
    assert result["rounds"] == 3 and result["trials_by_round"] == [32, 32, 3]
    assert result["tried"] == sum(result["trials_by_round"])
    assert "fictional classroom records" in sql and "Instructor" in sql
    early = suite.plan_set(pack, per_round=1)
    assert early.trials_by_round == (1, 1) and len(early.steps) == 1
    assert suite.plan_set(pack, seconds=0).trials_by_round == ()
    assert suite.evaluate(replace(plan, origin="local"), "110")[0]["plan"] != result["plan"]
