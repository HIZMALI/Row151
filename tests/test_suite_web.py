from hashlib import sha256

import httpx
import pytest

from row151 import web
from row151.sources import Fixture, PublicCache, Snapshot
from row151.pack import parse

pytestmark = pytest.mark.anyio


def visit(server):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=server), base_url="http://localhost")


async def test_no_refresh_on_selection_and_download(raw, monkeypatch, tmp_path):
    class Provider:
        calls = 0
        def read(self):
            self.calls += 1
            if self.calls > 1:
                raise OSError("unavailable")
            return raw

    provider = Provider()
    monkeypatch.setenv("ROW151_STATE",str(tmp_path))
    cache = PublicCache(provider, ttl=0)
    server = web.create_app(cache)
    async with visit(server) as one, visit(server) as two:
        data = (await one.get("/api/test-set")).json()
        assert data["source"]["status"] == "fresh"
        monkeypatch.setattr(web,"plan_set",lambda _: pytest.fail("A subset cannot trigger search"))
        for client,mask,number in ((one,"110",3),(two,"111",4),(one,"000",0)):
            body = dict(plan=data["plan"], mask=mask)
            selected = await client.post("/api/test-set",json=body)
            assert "set-cookie" not in selected.headers
            checked = selected.json()
            assert checked["mask"] == mask and len(checked["caught"]) == number
            assert checked["source"]["status"] == "cached"
            download = await client.post("/api/test-set/download",json=body)
            assert download.headers["content-disposition"] == 'attachment; filename="row151-test-set.sql"'
            assert download.headers["X-Row151-Digest"] == sha256(download.content).hexdigest() == checked["digest"]
            assert download.content.count(b"CREATE TABLE students") == 1
        assert provider.calls == 1
        assert (await two.get("/api/test-set")).json()["source"]["status"] == "stale"
        assert provider.calls == 2
        assert not list(tmp_path.iterdir())


async def test_fallback_and_changed_snapshot(raw):
    class Down:
        def read(self):
            raise OSError("offline")
    cache = PublicCache(Down())
    async with visit(web.create_app(cache)) as client:
        data = (await client.get("/api/test-set")).json()
        assert data["source"]["status"] == "fallback" and data["verified"]
        cache.local = Snapshot(parse(raw+b" "), "local", "changed")
        for url in ("/api/test-set", "/api/test-set/download"):
            assert (await client.post(url,json=dict(plan=data["plan"],mask="110"))).status_code == 409


async def test_bad_masks_bodies_and_stale_plans():
    async with visit(web.create_app(PublicCache(Fixture()))) as client:
        initial = (await client.get("/api/test-set")).json()
        good = dict(plan=initial["plan"], mask="110")
        for url in ("/api/test-set", "/api/test-set/download"):
            for name in ("sql","path","file","url","gateway","actions","connector","student"):
                assert (await client.post(url,json={**good,name:"bad"})).status_code == 400
            for mask in (None, True, 1, [1], {}, "01111", "01a"):
                assert (await client.post(url,json={**good,"mask":mask})).status_code == 400
            for mask in ("","1","1111"):
                assert (await client.post(url,json={**good,"mask":mask})).status_code == 422
            assert (await client.post(url,json={**good,"plan":"0"*64})).status_code == 409
            assert (await client.post(url,json={**good,"mask":"1"*300})).status_code == 413
            assert (await client.post(url,content=b'{"mask":1,"mask":1}',headers={"Content-Type":"application/json"})).status_code == 400
            assert (await client.post(url,json=good,headers={"Sec-Fetch-Site":"cross-site"})).status_code == 403
        assert (await client.get("/api/test-set?url=x")).status_code == 400
        assert (await client.get("/api/test-set/download")).status_code == 404
    async with visit(web.create_app()) as restarted:
        assert (await restarted.post("/api/test-set/download",json=good)).status_code == 409


async def test_shared_request_budget():
    async with visit(web.create_app(limiter=web.Limiter(limit=1))) as client:
        assert (await client.get("/api/roster/preview")).status_code == 200
        assert (await client.get("/api/test-set")).status_code == 429
