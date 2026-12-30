"""One worker. Visitors can choose a built-in assignment or replay a verified selection."""
from collections import deque
from contextlib import closing
import json
from pathlib import Path
import re
from threading import Lock
from time import monotonic

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.concurrency import run_in_threadpool

from .engine import ASSIGNMENTS, MAX_TRIALS, SECONDS, database, differences, results, search, sizes
from .pack import unique_keys
from .sources import PublicCache, source
from .suite import MAX_STEPS, SET_SECONDS, InvalidSelection, evaluate, plan_set

BUDGETS = dict(trials=MAX_TRIALS, single_ms=round(SECONDS * 1000),
               steps=MAX_STEPS, set_seconds=SET_SECONDS, assignments=len(ASSIGNMENTS))
STATIC = Path(__file__).resolve().parent / "static"
HEADERS = {
    "Content-Security-Policy": "default-src 'self'; base-uri 'none'; frame-ancestors 'none'; "
                               "form-action 'none'; object-src 'none'",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "Cache-Control": "no-store",
}


class Limiter:
    def __init__(self, limit=90, period=60):
        self.period, self.limit = period, limit
        self.hits = deque()
        self.lock = Lock()

    def allowed(self):
        with self.lock:
            current = monotonic()
            while self.hits and self.hits[0] <= current - self.period:
                self.hits.popleft()
            if len(self.hits) >= self.limit:
                return False
            self.hits.append(current)
            return True


def error(status):
    return JSONResponse({"error": "Request unavailable"}, status_code=status, headers=HEADERS)


def process(cache, case, operation):
    snapshot = cache.get()
    assignment = ASSIGNMENTS[case]
    if operation == "preview":
        with closing(database(snapshot.pack)) as db:
            base = results(db, assignment)
        data = dict(goal=assignment.goal, queries=assignment.queries, labels=assignment.labels,
                    before=sizes(base), already=differences(base))
    else:
        finding = search(snapshot.pack, assignment)
        if operation == "proof.sql":
            return Response(finding.proof, media_type="application/sql",
                            headers={"Content-Disposition": 'attachment; filename="proof.sql"',
                                     "X-Row151-Source": snapshot.status,
                                     "X-Row151-Verified": snapshot.verified_at})
        data = finding.summary()
    return JSONResponse(dict(**data, students=len(snapshot.pack.students),
                             submissions=len(snapshot.pack.submissions), version=snapshot.pack.version,
                             source=snapshot.meta(), budgets=BUDGETS, case=case))


class TestSets:
    """Cache one immutable server plan. Each request has its own selection and DB."""

    def __init__(self, cache):
        self.cache = cache
        self.lock = Lock()
        self.plan = None

    def build(self):
        snap = self.cache.get()
        with self.lock:
            if self.plan is None or self.plan.pack != snap.pack or self.plan.reason:
                self.plan = plan_set(snap.pack)
            plan = self.plan.for_source(snap.status)
        data, _ = evaluate(plan, plan.full)
        return JSONResponse(dict(**data, source=snap.meta()))

    def select(self, data, download):
        if (type(data) is not dict or set(data) != {"plan", "mask"}
                or type(data["plan"]) is not str or not re.fullmatch("[0-9a-f]{64}", data["plan"])
                or type(data["mask"]) is not str or not re.fullmatch("[01]{0,4}", data["mask"])):
            return error(400)
        snap = self.cache.peek()
        with self.lock:
            plan = self.plan.for_source(snap.status) if self.plan else None
        if plan is None or plan.pack != snap.pack or plan.token != data["plan"]:
            return error(409)
        try:
            result, script = evaluate(plan, data["mask"])
        except InvalidSelection:
            return error(422)
        latest = self.cache.peek()
        if latest.pack != snap.pack or plan.for_source(latest.status).token != plan.token:
            return error(409)
        if download:
            return Response(script, media_type="application/sql", headers={
                "Content-Disposition": 'attachment; filename="row151-test-set.sql"',
                "X-Row151-Digest": result["digest"], "X-Row151-Source": snap.status,
            })
        return JSONResponse(dict(**result, source=snap.meta()))


def create_app(cache=None, limiter=None):
    server = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False)
    cache = cache or PublicCache(source())
    limiter = limiter or Limiter()
    sets = TestSets(cache)

    @server.middleware("http")
    async def guard(request: Request, call_next):
        if request.url.query or request.headers.get("content-encoding"):
            return error(400)
        if request.headers.get("sec-fetch-site") == "cross-site" and request.url.path != "/":
            return error(403)
        try:
            length = int(request.headers.get("content-length", "0"))
            if not 0 <= length <= 256:
                return error(413)
            if request.method != "POST" and (length or "transfer-encoding" in request.headers):
                return error(400)
            if request.url.path.startswith("/api/") and not limiter.allowed():
                return error(429)
            response = await call_next(request)
        except ValueError:
            return error(400)
        except Exception:
            return error(503)
        response.headers.update(HEADERS)
        return response

    @server.get("/")
    def home():
        return FileResponse(STATIC / "index.html")

    @server.get("/static/{asset}")
    def static(asset: str):
        if asset not in {"sheet.css", "sheet.js", "set.js", "mark.svg", "hand.woff2"}:
            return error(404)
        return FileResponse(STATIC / asset)

    @server.get("/api/{case}/{operation}")
    def read(case: str, operation: str):
        if case not in ASSIGNMENTS or operation not in ("preview", "proof.sql"):
            return error(404)
        return process(cache, case, operation)

    @server.get("/api/test-set")
    def build_set():
        return sets.build()

    @server.post("/api/search")
    @server.post("/api/test-set")
    @server.post("/api/test-set/download")
    async def run(request: Request):
        if request.headers.get("content-type", "").split(";")[0] != "application/json":
            return error(415)
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > 256:
                return error(413)
            body.extend(chunk)
        try:
            data = json.loads(body.decode("utf8"), object_pairs_hook=unique_keys)
        except (ValueError, RecursionError):
            return error(400)
        if request.url.path != "/api/search":
            return await run_in_threadpool(sets.select, data, request.url.path.endswith("/download"))
        if (type(data) is not dict or set(data) != {"case"} or type(data["case"]) is not str
                or data["case"] not in ASSIGNMENTS):
            return error(400)
        return await run_in_threadpool(process, cache, data["case"], "search")

    return server


app = create_app()
