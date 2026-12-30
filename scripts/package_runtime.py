"""Build a deterministic production tar from tested working files, including uncommitted changes."""
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import tarfile

from row151.pack import ROOT, SAMPLE, parse
from scripts.verify_sprite import check, matches

FILES = (
    "requirements.txt", "sample/course-pack.json",
    "row151/__init__.py", "row151/__main__.py", "row151/box.py", "row151/cli.py",
    "row151/engine.py", "row151/pack.py", "row151/personal.py", "row151/sources.py", "row151/web.py",
    "row151/suite.py", "row151/static/set.js",
    "row151/static/Caveat-LICENSE.txt", "row151/static/hand.woff2", "row151/static/index.html",
    "row151/static/mark.svg", "row151/static/sheet.css", "row151/static/sheet.js",
    "scripts/__init__.py", "scripts/serve-sprite.sh", "scripts/setup-sprite.sh",
    "scripts/start_reader.py", "scripts/verify_sprite.py",
)


def build(path):
    parse(SAMPLE.read_bytes(), public=True)
    path.parent.mkdir(exist_ok=True)
    expected = {}
    with tarfile.open(path, "w") as out:
        for name in FILES:
            source = ROOT / name
            check(source.resolve() == source and source.is_file())
            data = source.read_bytes()
            if name.endswith(".sh"):
                data = data.replace(b"\r\n", b"\n")
                check(b"\r" not in data and data.startswith(b"#!/usr/bin/env bash\n"))
            expected[name] = data
            entry = tarfile.TarInfo(name)
            entry.size = len(data)
            entry.mode = 0o700 if name.endswith(".sh") else 0o600
            out.addfile(entry, BytesIO(data))
    with tarfile.open(path) as result:
        check(result.getnames() == list(FILES))
        for item in result:
            check(item.isfile() and result.extractfile(item).read() == expected[item.name])
        raw = result.extractfile("sample/course-pack.json").read()
    check(raw == SAMPLE.read_bytes())
    return dict(files=len(FILES), sha256=sha256(path.read_bytes()).hexdigest(),
                working=matches(SAMPLE.read_bytes()), archived=matches(raw), scripts_lf=True)


if __name__ == "__main__":
    import json
    print(json.dumps(build(ROOT / ".tools" / "private-runtime.tar"), indent=2))
