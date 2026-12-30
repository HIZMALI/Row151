from contextlib import closing
import sqlite3

import httpx
import pytest

from row151.engine import ASSIGNMENTS, results, search, replay
from row151.sources import Fixture, PublicCache
from row151.web import Limiter, create_app

pytestmark = pytest.mark.anyio


def visitor(server):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=server), base_url="http://localhost")


@pytest.fixture
async def client():
    async with visitor(create_app(PublicCache(Fixture()))) as cli:
        yield cli


@pytest.mark.parametrize("case",["roster","repeat","cutoff"])
async def test_standalone_download(client, pack, case):
    response = await client.get(f"/api/{case}/proof.sql")
    assert response.status_code == 200
    assert response.headers["content-disposition"] == 'attachment; filename="proof.sql"'
    before = (await client.get(f"/api/{case}/preview")).json()
    run = (await client.post("/api/search", json={"case":case})).json()
    assert before["before"] == run["before"] and run["verified"]
    assert run["source"]["status"] == "local" and run["source"]["verified_at"]
    f = search(pack, ASSIGNMENTS[case])
    assert replay(response.text) == f.before + f.after
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript(response.text)
        assert results(db, ASSIGNMENTS[case]) == f.after


async def test_visitors_are_isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("ROW151_STATE", str(tmp_path))
    server = create_app(PublicCache(Fixture()))
    async with visitor(server) as one, visitor(server) as two:
        a = await one.post("/api/search", json={"case":"roster"})
        b = await two.get("/api/roster/preview")
        assert a.json()["after"] == [151,150,151] and b.json()["before"] == [150]*3
        assert "insert" not in b.json()
        assert "set-cookie" not in a.headers and "set-cookie" not in b.headers
        assert (await one.get("/api/roster/preview")).json() == b.json()
        assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("key",["sql","path","url","command","action","variant","connector","student_ids","name"])
async def test_reject_extra_fields(client, key):
    response = await client.post("/api/search", json={"case":"roster",key:"private-value"})
    assert response.status_code == 400 and "private-value" not in response.text


@pytest.mark.parametrize("path", [
    "/api/approve", "/api/audit", "/api/upload", "/api/export", "/api/sync", "/openapi.json",
    "/docs", "/static/%2e%2e%2Fsample%2Fcourse-pack.json", "/.state/memory.sqlite3",
    "/static/sheet.js?key=value", "/api/roster/preview?url=test", "/api/any/preview",
    "/api/roster/approve", "/sample/course-pack.json", "/api/gateway",
])
async def test_only_public_routes(client,path):
    assert (await client.get(path)).status_code in (400,404,405)


async def test_reject_malformed_and_oversize(client):
    for value in ([], {}, {"case":"not-known"}, {"case":[]}, {"case":True}):
        assert (await client.post("/api/search",json=value)).status_code == 400
    headers = {"content-type":"application/json"}
    assert (await client.post("/api/search", content=b"{}", headers={})).status_code == 415
    for body in (b'{"case":"roster","case":"cutoff"}',b"\xff",b"invalid"):
        assert (await client.post("/api/search",content=body,headers=headers)).status_code == 400
    assert (await client.post("/api/search", content=b" "*257,headers=headers)).status_code == 413
    async def chunked():
        yield b" "*200
        yield b" "*100
    assert (await client.post("/api/search", content=chunked(), headers=headers)).status_code == 413
    assert (await client.post("/api/search", json={"case":"roster"},
                              headers={"Sec-Fetch-Site":"cross-site"})).status_code == 403


async def test_rate_and_redaction():
    class Unreachable:
        def read(self):
            raise OSError("secret internal.example")
    app = create_app(PublicCache(Unreachable()), Limiter(1))
    async with visitor(app) as cli:
        first = await cli.get("/api/roster/preview")
        assert first.json()["source"]["status"] == "fallback"
        assert "secret" not in first.text and "internal" not in first.text
        assert (await cli.get("/api/roster/preview")).status_code == 429
        home = await cli.get("/")
        assert home.status_code == 200 and "frame-ancestors 'none'" in home.headers["content-security-policy"]
