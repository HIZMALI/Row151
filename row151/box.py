"""Bounded Box operations. The Sprite supplies the route and the credential."""
from dataclasses import dataclass
import json
import os
import re
import subprocess
from urllib.parse import urlsplit

import httpx

from .pack import MAX_BYTES, unique_keys


class Unavailable(Exception):
    """Never include private gateway data in public exceptions."""


def require(condition):
    if not condition:
        raise Unavailable("Connector check failed")


def identifier(value):
    require(isinstance(value, str) and re.fullmatch(r"[1-9][0-9]{0,22}", value))
    return value


@dataclass(frozen=True)
class Gateway:
    base: str
    api: str
    upload: str | None

    @classmethod
    def from_discovery(cls, data):
        require(isinstance(data, dict) and data.get("match") == "connected")
        connector = data.get("connector")
        require(isinstance(connector, dict))
        provider = connector.get("provider", connector.get("provider_slug"))
        if isinstance(provider, dict):
            provider = provider.get("slug")
        require(isinstance(provider, str) and provider.lower() == "box")
        base, snippet = connector.get("gateway_base_url"), connector.get("usage_snippet")
        require(isinstance(base, str) and isinstance(snippet, str))
        base = base.rstrip("/")
        try:
            url = urlsplit(base)
        except ValueError:
            raise Unavailable("Invalid gateway") from None
        require(url.scheme in ("http", "https") and url.netloc == "sprite.internal")
        require(not url.query and not url.fragment and re.fullmatch(r"(/[a-zA-Z0-9_.~-]+)+", url.path))
        require(not any(p in (".", "..") for p in url.path.split("/")))

        # Inspect text only. Never execute a snippet or infer an upload host from a read URL.
        roots, uploads = set(), set()
        # Some connector examples assign the discovered URL to a shell variable.
        # Only a unique, literal binding is meaningful. Never expand shell syntax.
        names = {"gateway", "GATEWAY", "gateway_base_url", "GATEWAY_BASE_URL"}
        assignments = re.findall(r"(?m)(?:^|\s)([A-Za-z_]\w*)=([^\s]+)", snippet)
        for name, value in assignments:
            if value[:1] in ("'", '"') and value[:1] == value[-1:]:
                value = value[1:-1]
            if value.rstrip("/") == base:
                require(sum(key == name for key, _ in assignments) == 1)
                names.add(name)
            else:
                names.discard(name)
        variables = "|".join(map(re.escape, sorted(names)))
        token = (r"(?<![\w./-])(?:" + re.escape(base)
                 + r"|\$(?:" + variables + r")|\$\{(?:" + variables + r")\})")
        for match in re.finditer(token + r"(/[a-zA-Z0-9_.~/-]+)", snippet):
            path = match[1]
            if not re.fullmatch(r"(?:/[\w~-]+)*/2\.0/[\w~-]+(?:/[\w~-]+)*/?", path):
                continue
            if path.endswith("/files/content"):
                uploads.add(path)
            elif re.search(r"/2\.0/(?:files|folders|users)(?:/|$)", path):
                roots.add(path.split("/2.0/")[0] + "/2.0")
        require(len(roots) == 1 and len(uploads) <= 1)
        return cls(base, roots.pop(), next(iter(uploads), None))


def discover():
    try:
        output = subprocess.run(
            ["sprite-env", "connectors", "find", "box"], check=True, timeout=4,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
        ).stdout
        require(len(output) <= 262144)
        return Gateway.from_discovery(json.loads(output, object_pairs_hook=unique_keys))
    except (OSError, subprocess.SubprocessError, ValueError, RecursionError):
        raise Unavailable("Discovery failed") from None


class Box:
    transient_reads = (429, 502, 503, 504)

    def __init__(self, gateway, file_id, folder_id=None, *, transport=None):
        self.gateway = gateway
        self.source_id = identifier(file_id)
        self.folder_id = identifier(folder_id) if folder_id else None
        self.transport = transport

    @classmethod
    def configured(cls, *, export=False):
        if not export and os.getenv("ROW151_BOX_READ_ONLY") == "1":
            return CourseReader(discover(), identifier(os.getenv("ROW151_BOX_FILE")))
        return cls(discover(), os.getenv("ROW151_BOX_FILE"),
                   os.getenv("ROW151_PROOFS_FOLDER") if export else None)

    def _request(self, method, suffix, *, cap=MAX_BYTES, **kwargs):
        gateway = self.gateway
        if method == "GET":
            require(re.fullmatch(r"/(?:files/[0-9]+(?:/content)?|folders/[0-9]+(?:/items)?)", suffix))
            path = gateway.api + suffix
        else:
            require(method == "POST" and suffix == gateway.upload and suffix is not None)
            path = suffix
        with httpx.Client(transport=self.transport, trust_env=False, follow_redirects=False,
                          timeout=httpx.Timeout(4, connect=2)) as client:
            for attempt in range(2 if method == "GET" else 1):
                try:
                    with client.stream(method, gateway.base + path,
                                       headers={"Accept-Encoding": "identity"}, **kwargs) as response:
                        if response.status_code in self.transient_reads and method == "GET" and not attempt:
                            continue
                        require(response.status_code == (200 if method == "GET" else 201))
                        require(response.headers.get("content-encoding", "identity") == "identity")
                        body = bytearray()
                        for chunk in response.iter_bytes():
                            require(len(body) + len(chunk) <= cap)
                            body.extend(chunk)
                        return bytes(body)
                except httpx.HTTPError:
                    if method != "GET" or attempt:
                        raise Unavailable("Gateway request failed") from None
        raise Unavailable("No reply")

    def _info(self, path, **params):
        try:
            data = json.loads(self._request("GET", path, params=params), object_pairs_hook=unique_keys)
            require(isinstance(data, dict))
            return data
        except (RecursionError, ValueError):
            raise Unavailable("Invalid metadata") from None

    def read(self):
        path = "/files/" + self.source_id
        info = self._info(path, fields="id,name,parent")
        require(info.get("name") == "course-pack.json" and info.get("id") == self.source_id)
        if self.folder_id:
            parent = info.get("parent")
            require(isinstance(parent, dict) and parent.get("id") and parent["id"] != self.folder_id)
        return self._request("GET", path + "/content")

    def check_destination(self):
        require(self.gateway.upload)
        info = self._info("/folders/" + identifier(self.folder_id), fields="id,name")
        require(info.get("name") == "Proofs" and info.get("id") == self.folder_id)

    def _find(self, name):
        self.check_destination()
        path = "/folders/" + self.folder_id
        offset = 0
        for _ in range(10):
            page = self._info(path + "/items", fields="id,name,type", limit=100, offset=offset)
            entries, total = page.get("entries"), page.get("total_count")
            require(type(entries) is list and type(total) is int and total >= 0)
            for entry in entries:
                require(isinstance(entry, dict))
                if entry.get("name") == name:
                    require(entry.get("type") == "file" and entry.get("id") != self.source_id)
                    return identifier(entry.get("id"))
            offset += len(entries)
            if offset >= total:
                return None
            require(entries)
        raise Unavailable("Cannot check all reports")

    def verify_report(self, name, content):
        file_id = self._find(name)
        if file_id is None:
            return False
        actual = self._request("GET", f"/files/{file_id}/content", cap=262144)
        require(actual == content)
        return True

    def create_report(self, name, content):
        require(re.fullmatch(r"row151-(roster|repeat|cutoff)-[a-f0-9]{64}\.md", name))
        require(self.gateway.upload and len(content) <= 262144)
        attrs = json.dumps({"name": name, "parent": {"id": identifier(self.folder_id)}})
        self._request("POST", self.gateway.upload, files=[
            ("attributes", (None, attrs, "application/json")),
            ("file", (name, content, "text/markdown")),
        ])


class CourseReader(Box):
    """Read only the exact approved path, using folder listings and file content."""

    transient_reads = (*Box.transient_reads, 500)

    def __init__(self, gateway, file_id=None, *, transport=None):
        require(gateway.api == "/2.0")
        self.gateway = gateway
        self.transport = transport
        self.folder_id = None
        self.source_id = identifier(file_id) if file_id is not None else None

    def _request(self, method, suffix, **kwargs):
        require(method == "GET" and re.fullmatch(r"/(?:files/[0-9]+/content|folders/[0-9]+/items)", suffix))
        return super()._request(method, suffix, **kwargs)

    def _child(self, parent, name, kind):
        offset = 0
        found = None
        for _ in range(10):
            page = self._info(f"/folders/{parent}/items", fields="type,id,name,parent",
                              limit=100, offset=offset)
            entries, total = page.get("entries"), page.get("total_count")
            require(isinstance(entries, list) and type(total) is int and total >= 0)
            require(page.get("offset", offset) == offset)
            for entry in entries:
                require(isinstance(entry, dict))
                if entry.get("name") != name:
                    continue
                require(found is None and entry.get("type") == kind)
                folder = entry.get("parent")
                require(isinstance(folder, dict) and folder.get("id") == parent)
                found = identifier(entry.get("id"))
            offset += len(entries)
            if offset >= total:
                require(offset == total and found is not None)
                return found
            require(entries)
        raise Unavailable("Incomplete folder listing")

    def resolve(self):
        project = self._child("0", "Row151", "folder")
        inputs = self._child(project, "Input", "folder")
        selected = self._child(inputs, "course-pack.json", "file")
        require(self.source_id is None or selected == self.source_id)
        self.source_id = selected
        return selected

    def read(self):
        return self._request("GET", f"/files/{self.resolve()}/content")
