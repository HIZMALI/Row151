"""Simulated HTTP only. The test host and paths are deliberately synthetic."""
from concurrent.futures import ThreadPoolExecutor
from email.parser import BytesParser
import json
from time import sleep

import httpx
import pytest

from row151.box import Box, Gateway, Unavailable, discover
from row151.personal import Instructor, ReviewNeeded
from row151.sources import PublicCache

BASE = "http://sprite.internal/synthetic/box"
API = "/synthetic/box/read/2.0/"
UPLOAD = "/synthetic/box/send/api/2.0/files/content"
INFO = dict(provider="box", gateway_base_url=BASE, usage_snippet=(
    f'curl "{BASE}/read/2.0/folders/0/items"\ncurl -X POST "$gateway/send/api/2.0/files/content"'))


def gateway(**changes):
    return Gateway.from_discovery({"match":"connected","connector":{**INFO,**changes}})


@pytest.mark.parametrize("patch", [
    dict(provider="github"), dict(gateway_base_url="https://api.box.com/2.0"),
    dict(gateway_base_url=BASE+"/../"), dict(gateway_base_url=BASE+"?secret=bad"),
    dict(gateway_base_url="http://sprite.internal@example.org/synthetic"),
    dict(usage_snippet=None), dict(usage_snippet="curl https://api.box.com/2.0/users/me"),
    dict(usage_snippet='curl "$gateway/example"'),
])
def test_reject_unknown_discovery(patch):
    with pytest.raises(Unavailable):
        gateway(**patch)


def test_discovery_requires_connected(monkeypatch):
    class Result:
        stdout = b'{"match":"restricted"}'
    def fake(args, **options):
        assert args == ["sprite-env", "connectors", "find", "box"]
        assert options["timeout"] and "shell" not in options
        return Result
    monkeypatch.setattr("row151.box.subprocess.run", fake)
    with pytest.raises(Unavailable):
        discover()
    Result.stdout = json.dumps({"match":"connected","connector":INFO}).encode()
    result = discover()
    assert result.base == BASE and result.api == "/read/2.0" and result.upload == "/send/api/2.0/files/content"
    assert gateway(usage_snippet="curl $gateway/2.0/users/me").upload is None


class FakeBox:
    def __init__(self, raw):
        self.raw = raw
        self.source_name = "course-pack.json"
        self.folder_name = "Proofs"
        self.source_parent = "35"
        self.report = None
        self.mode = "normal"
        self.posts = self.reads = self.checks = self.readbacks = 0
        self.box = Box(gateway(), "11", "22", transport=httpx.MockTransport(self.handle))

    def handle(self, request):
        path = request.url.path
        assert request.url.host == "sprite.internal" and "Authorization" not in request.headers
        if request.method == "POST":
            assert path == UPLOAD
            self.posts += 1
            if self.mode == "lost":
                raise httpx.ReadTimeout("sensitive")
            mime = b'Content-Type: ' + request.headers["Content-Type"].encode() + b'\r\n\r\n'
            info, file = BytesParser().parsebytes(mime + request.read()).get_payload()
            meta = json.loads(info.get_payload(decode=True))
            assert meta["parent"]["id"] == "22" and meta["name"] == file.get_filename()
            self.report = (meta["name"], file.get_payload(decode=True))
            if self.mode == "timeout":
                raise httpx.ReadTimeout("sensitive")
            return httpx.Response(201, json={"entries":[{"id":"33"}]})
        assert request.method == "GET"
        if path == API + "files/11":
            return httpx.Response(200, json={"id":"11","name":self.source_name,"parent":{"id":self.source_parent}})
        if path == API + "files/11/content":
            self.reads += 1
            if self.mode == "denied":
                return httpx.Response(403, text="private")
            if self.mode == "down":
                raise httpx.ConnectError("sensitive")
            if self.mode == "redirect":
                return httpx.Response(302, headers={"Location":"https://example.invalid/private"})
            if self.mode == "large":
                return httpx.Response(200, content=b"!"*65537)
            return httpx.Response(200, content=self.raw)
        if path == API + "folders/22":
            return httpx.Response(200, json={"id":"22","name":self.folder_name})
        if path == API + "folders/22/items":
            self.checks += 1
            if self.mode == "changed":
                self.raw += b" "
            entries = [{"id":"33","type":"file","name":self.report[0]}] if self.report else []
            return httpx.Response(200, json={"entries":entries,"total_count":len(entries)})
        if path == API + "files/33/content":
            self.readbacks += 1
            return httpx.Response(200, content=b"other" if self.mode == "corrupt" else self.report[1])
        pytest.fail("Unexpected route")


@pytest.fixture
def remote(raw):
    return FakeBox(raw)


@pytest.mark.parametrize("mode,attempts", [("down",2),("denied",1),("redirect",1),("large",1)])
def test_bounded_gateway_failures(remote, mode, attempts):
    remote.mode = mode
    with pytest.raises(Unavailable):
        remote.box.read()
    assert remote.reads == attempts


def test_fixed_metadata(remote):
    remote.source_name = "other.json"
    with pytest.raises(Unavailable):
        remote.box.read()
    remote.source_name = "course-pack.json"
    remote.source_parent = "22"
    with pytest.raises(Unavailable):
        remote.box.read()
    assert remote.reads == 0
    remote.folder_name = "Other"
    with pytest.raises(Unavailable):
        remote.box.verify_report("anything", b"")
    with pytest.raises(Unavailable):
        Box(gateway(), "11/../files")


@pytest.fixture
def approved(tmp_path, remote):
    cli = Instructor(tmp_path, remote.box)
    cli.audit("roster")
    cli.approve("roster")
    return cli


@pytest.mark.parametrize("mode",["normal","timeout"])
def test_upload_readback_and_second_export(remote, approved, mode):
    remote.mode = mode
    approved.export("roster")
    assert remote.posts == 1 and remote.readbacks == 1 and remote.checks == 2
    assert b"| B" in remote.report[1] and b"Missing" in remote.report[1]
    approved.export("roster")
    assert remote.posts == 1 and remote.readbacks == 2


def test_uncertain_upload_checks_before_retry(remote, approved):
    remote.mode = "lost"
    with pytest.raises(Unavailable):
        approved.export("roster")
    assert remote.posts == 1 and remote.checks == 2
    remote.mode = "normal"
    approved.export("roster")
    assert remote.posts == 2 and remote.checks == 4 and remote.readbacks == 1


def test_corrupted_report_never_overwritten(remote, approved):
    remote.mode = "corrupt"
    for _ in range(2):
        with pytest.raises(Unavailable):
            approved.export("roster")
    assert remote.posts == 1


def test_changed_while_checking_target(remote, approved):
    remote.mode = "changed"
    with pytest.raises(ReviewNeeded):
        approved.export("roster")
    assert remote.posts == 0


def test_refresh_and_pinning(remote):
    clock = [0]
    cache = PublicCache(remote.box, ttl=10, clock=lambda:clock[0])
    remote.mode = "down"
    assert cache.get().status == "fallback"
    assert cache.get().status == "fallback" and remote.reads == 2
    clock[0] = 21
    remote.mode = "normal"
    first = cache.get()
    assert first.status == "fresh" and cache.get().status == "cached"
    clock[0] = 32
    remote.raw += b" "
    stale = cache.get()
    assert stale.status == "stale" and stale.verified_at == first.verified_at
    assert stale.pack is first.pack
    assert PublicCache(remote.box).get().status == "fallback"


def test_single_refresh(raw):
    class Slow:
        calls = 0
        def read(self):
            self.calls += 1
            sleep(0.04)
            return raw
    provider = Slow()
    cache = PublicCache(provider)
    with ThreadPoolExecutor(max_workers=8) as pool:
        statuses = list(pool.map(lambda i:cache.get().status, range(8)))
    assert statuses.count("fresh") == 1 and statuses.count("cached") == 7
    assert provider.calls == 1

def test_read_only_preflight(remote, monkeypatch, capsys):
    from scripts.verify_sprite import verify
    monkeypatch.setattr(Box, "configured", lambda **kwargs: remote.box)
    verify()
    output = capsys.readouterr().out
    assert "PASS connected" in output and "clean replay" in output and "internal" not in output
    assert remote.posts == 0
    remote.raw += b" "
    with pytest.raises(ValueError):
        verify()


def test_preflight_refuses_missing_upload_route(remote):
    remote.box.gateway = gateway(usage_snippet="curl $GATEWAY_BASE_URL/2.0/users/me")
    with pytest.raises(Unavailable):
        remote.box.check_destination()
    assert remote.posts == 0
