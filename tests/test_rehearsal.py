"""No network. Regression tests for the private, strictly read-only service."""
import json

import httpx
import pytest

from row151.box import Box, CourseReader, Gateway, Unavailable
from scripts import verify_sprite

BASE = "http://sprite.internal/synthetic-reader"
EXAMPLE = f'READER="{BASE}"\ncurl "$READER/2.0/folders/0/items"'


def routes(text=EXAMPLE, base=BASE, provider="box"):
    return Gateway.from_discovery({
        "match": "connected", "connector": {
            "gateway_base_url": base, "provider": provider, "usage_snippet": text,
        },
    })


class FixtureNetwork:
    def __init__(self, raw):
        self.raw = raw
        self.calls = []
        self.redirect = False
        self.children = {
            "0": [dict(id="7", name="Row151", type="folder", parent={"id":"0"})],
            "7": [dict(id="8", name="Input", type="folder", parent={"id":"7"})],
            "8": [dict(id="9", name="course-pack.json", type="file", parent={"id":"8"})],
        }

    def handle(self, request):
        assert request.method == "GET" and "Authorization" not in request.headers
        assert str(request.url).startswith(BASE + "/2.0/")
        suffix = request.url.path.split("/2.0/")[1]
        self.calls.append(suffix)
        if suffix == "files/9/content":
            if self.redirect:
                return httpx.Response(302, headers={"Location":"https://example.invalid/"})
            return httpx.Response(200, content=self.raw)
        name, parent, items = suffix.split("/")
        assert name == "folders" and items == "items"
        entries = self.children[parent]
        return httpx.Response(200, json={"total_count":len(entries), "entries":entries})

    def reader(self, file_id=None):
        return CourseReader(routes(), file_id, transport=httpx.MockTransport(self.handle))


def test_read_without_upload_then_full_refusal(raw, monkeypatch):
    net = FixtureNetwork(raw)
    reader = net.reader()
    monkeypatch.setattr(verify_sprite, "discover", routes)
    monkeypatch.setattr(verify_sprite, "CourseReader", lambda _: reader)
    result = verify_sprite.verify(read_only=True)
    assert result["raw_match"] and result["json_match"] and result["bytes"] == 2334
    assert result["students"] == result["submissions"] == 150
    assert result["cases"] == ["roster", "repeat", "cutoff"]
    assert net.calls == ["folders/0/items", "folders/7/items", "folders/8/items", "files/9/content"]
    assert not reader.gateway.upload
    with pytest.raises(Unavailable):
        Box(routes(), "9", "10", transport=reader.transport).check_destination()
    assert len(net.calls) == 4


@pytest.mark.parametrize("method", ["POST","PUT","PATCH","DELETE"])
def test_no_write_verbs(raw, method):
    net = FixtureNetwork(raw)
    with pytest.raises(Unavailable):
        net.reader()._request(method, "/files/9/content")
    assert not net.calls


@pytest.mark.parametrize("override", [
    dict(text=EXAMPLE + '\ncurl "$READER/other/2.0/files/7/content"'),
    dict(text=EXAMPLE + "\nREADER=https://example.invalid"),
    dict(text='curl "$UNKNOWN/2.0/files/3/content"'),
    dict(base="https://example.invalid/", text="curl $gateway/2.0/folders/0/items"),
    dict(provider="other"),
    dict(text="curl $gateway/unknown/2.0/folders/0/items"),
])
def test_ambiguous_or_wrong_connection(override):
    with pytest.raises(Unavailable):
        CourseReader(routes(**override))


@pytest.mark.parametrize("fault", ["missing","parent","duplicate","type","pin","redirect"])
def test_reject_unverified_path(raw, fault):
    net = FixtureNetwork(raw)
    entry = net.children["8"][0]
    if fault == "missing":
        net.children["7"].clear()
    elif fault == "parent":
        entry["parent"]["id"] = "7"
    elif fault == "duplicate":
        net.children["8"].append(entry.copy())
    elif fault == "type":
        entry["type"] = "folder"
    elif fault == "redirect":
        net.redirect = True
    with pytest.raises(Unavailable):
        net.reader("11" if fault == "pin" else "9").read()
    assert len(net.calls) <= 4


@pytest.mark.parametrize("whitespace", [True, False])
def test_approval_checks_remain_distinct(raw, monkeypatch, whitespace):
    changed = raw + b"\n" if whitespace else raw.replace(b"52", b"51")
    net = FixtureNetwork(changed)
    monkeypatch.setattr(verify_sprite, "discover", routes)
    monkeypatch.setattr(verify_sprite, "CourseReader", lambda _: net.reader())
    checks = verify_sprite.matches(changed)
    assert checks["json_match"] is whitespace and not checks["raw_match"]
    with pytest.raises(ValueError):
        verify_sprite.verify(read_only=True)


def test_pinned_web_provider_needs_file_but_never_folder(monkeypatch):
    monkeypatch.setattr("row151.box.discover", routes)
    monkeypatch.setenv("ROW151_BOX_READ_ONLY", "1")
    monkeypatch.setenv("ROW151_PROOFS_FOLDER","123")
    monkeypatch.delenv("ROW151_BOX_FILE", raising=False)
    with pytest.raises(Unavailable):
        Box.configured()
    monkeypatch.setenv("ROW151_BOX_FILE", "9")
    web = Box.configured()
    assert isinstance(web, CourseReader) and web.source_id == "9" and web.folder_id is None
