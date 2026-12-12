"""Authenticated bridge with a serial job queue and disposable STA process per job."""

import asyncio
import base64
import hashlib
import hmac
import json
import multiprocessing
import secrets
import shutil
import threading
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import ValidationError
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from .compile import compile_plan, compile_revision
from .protocol import CHUNK, MAX_FILE, MAX_REQUEST, MESSAGES, Download, capabilities, credentials

TERMINAL = {"done", "failed", "cancelled", "timeout"}


@dataclass
class Job:
    job: str
    digest: str
    spec: dict
    state: str = "queued"
    cancel: threading.Event = field(default_factory=threading.Event)
    result: dict = field(default_factory=dict)


@dataclass
class Lease:
    touched: float = field(default_factory=time.monotonic)
    jobs: dict[str, Job] = field(default_factory=dict)
    requests: dict[str, str] = field(default_factory=dict)


class Rejected(Exception):
    def __init__(self, code, message):
        self.code = code
        super().__init__(message)


def execute(spec, folder, cancel, timeout, notify=None):
    """Never forcibly close SOLIDWORKS. Terminate only the job's own COM helper after a grace period."""
    from .worker import run_worker

    ctx = multiprocessing.get_context("spawn")
    abort = ctx.Event()
    reader, writer = ctx.Pipe(duplex=False)
    child = ctx.Process(target=run_worker, args=(writer, spec, folder, abort))
    deadline = time.monotonic() + timeout
    child.start()
    writer.close()
    reason = None
    try:
        while True:
            now = time.monotonic()
            if not reason and (cancel.is_set() or now >= deadline):
                reason = "cancelled" if cancel.is_set() else "timeout"
                abort.set()
                deadline = now + 5
            if reader.poll(0.1):
                try:
                    state, result = reader.recv()
                except EOFError:
                    return reason or "failed", {"error": "worker exited unexpectedly"}
                if state == "progress":
                    if notify and not reason:
                        notify(result)
                elif reason:
                    return reason, {}
                else:
                    return state, result
            if reason and now >= deadline:
                return reason, {
                    "warning": "COM helper stopped. Check the dedicated desktop for open documents or dialogs before retrying."
                }
    finally:
        reader.close()
        child.join(timeout=1)
        if child.is_alive():
            child.terminate()
            child.join(3)
        if child.is_alive():
            child.kill()
            child.join()
        child.close()


def file_manifest(folder: Path, names: list[str]) -> dict:
    manifest = {}
    for name in names:
        # Only fixed, generated filenames are published. Never enumerate arbitrary files.
        Download(session="0" * 32, job="0" * 32, name=name)
        path = folder / name
        size = path.stat().st_size
        if not 0 < size <= MAX_FILE or path.is_symlink() or path.resolve().parent != folder:
            raise ValueError("Invalid generated artifact")
        with path.open("rb") as stream:
            manifest[name] = {"bytes": size, "sha256": hashlib.file_digest(stream, "sha256").hexdigest()}
    if not manifest:
        raise ValueError("No native artifacts")
    return manifest


def copy_parent(folder: Path, spec: dict):
    """Copy a verified, service-owned part into the new job. Never open the parent in COM."""
    revision = spec["revise"]
    source = folder.parent / revision["source_job"] / f"part{revision['part']}.SLDPRT"
    if source.resolve() != source or not source.is_file() or source.stat().st_nlink != 1:
        raise ValueError("Unsafe revision source")
    digest = hashlib.sha256()
    with source.open("rb") as src, (folder / "source.SLDPRT").open("xb") as dst:
        while block := src.read(CHUNK):
            if dst.tell() + len(block) > MAX_FILE:
                raise ValueError("Oversized revision source")
            digest.update(block)
            dst.write(block)
    if not hmac.compare_digest(digest.hexdigest(), revision["source_sha256"]):
        raise ValueError("Native source digest changed")


def public(job):
    return {"job": job.job, "state": job.state, **job.result}


class Bridge:
    def __init__(self, root: Path, runner=execute, timeout=180, ttl=3600):
        self.token = credentials()
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.timeout = timeout
        self.ttl = ttl
        self.runner = runner
        self.sessions = {}
        self.queue = asyncio.Queue(maxsize=32)

    def audit(self, event, **fields):
        # Neither session capabilities, credentials, plans, stack traces nor user filenames go to logs.
        record = {"time": time.time(), "event": event, **fields}
        with (self.root / "audit.jsonl").open("a", encoding="utf-8") as out:
            out.write(json.dumps(record, separators=(",", ":")) + "\n")

    async def serve(self):
        while True:
            try:
                item = await asyncio.wait_for(self.queue.get(), timeout=30)
            except TimeoutError:
                self.expire()
                continue
            if item is None:
                return
            job = item
            if job.cancel.is_set():
                job.state = "cancelled"
                continue
            job.state = "running"
            folder = self.root / job.job
            try:
                folder.mkdir(mode=0o700)
                self.audit("started", job=job.job)

                # Progress travels over the process pipe. Keep the latest bounded update
                # available to reconnecting clients without retaining a transcript.
                def notify(progress, current=job):
                    current.result = {"progress": progress}

                if "revise" in job.spec:
                    await asyncio.to_thread(copy_parent, folder, job.spec)
                if job.cancel.is_set():
                    job.state = "cancelled"
                    continue
                state, result = await asyncio.to_thread(
                    self.runner, job.spec, folder, job.cancel, self.timeout, notify
                )
                if "revise" in job.spec:
                    (folder / "source.SLDPRT").unlink(missing_ok=True)
                if state not in TERMINAL:
                    raise ValueError("Invalid worker state")
                if state == "done":
                    result["files"] = await asyncio.to_thread(file_manifest, folder, result["files"])
                if job.cancel.is_set():
                    state, result = (
                        "cancelled",
                        {"warning": result.get("warning")} if "warning" in result else {},
                    )
                job.state, job.result = state, result
            except Exception:  # noqa: BLE001 - isolate job failures without killing the queue
                job.state, job.result = "failed", {"error": "native worker or artifact failure"}
            finally:
                if job.state != "done":
                    shutil.rmtree(folder, ignore_errors=True)
                job.spec.clear()
                self.audit("finished", job=job.job, state=job.state)

    def expire(self):
        for token, lease in list(self.sessions.items()):
            if time.monotonic() - lease.touched > self.ttl and all(
                j.state in TERMINAL for j in lease.jobs.values()
            ):
                self.close(token)

    def close(self, token):
        lease = self.sessions[token]
        if any(j.state not in TERMINAL for j in lease.jobs.values()):
            raise Rejected(409, "Cancel outstanding jobs before closing")
        for job in lease.jobs.values():
            shutil.rmtree(self.root / job.job, ignore_errors=True)
        del self.sessions[token]
        self.audit("closed")

    def dispatch(self, action, msg):
        self.expire()
        if action == "capabilities":
            return {
                **capabilities(),
                "session_ttl_seconds": self.ttl,
                "job_timeout_seconds": self.timeout,
            }
        if action == "open":
            if len(self.sessions) >= 16:
                raise Rejected(429, "Session capacity reached")
            session = secrets.token_hex(16)
            self.sessions[session] = Lease()
            return {"session": session, "ttl_seconds": self.ttl}
        lease = self.sessions.get(msg.session)
        if not lease:
            raise Rejected(404, "Unknown or expired session")
        lease.touched = time.monotonic()
        if action == "close":
            self.close(msg.session)
            return {"closed": True}
        if action in ("submit", "revise"):
            canonical = json.dumps(
                msg.model_dump(exclude={"session", "request_id"}),
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            )
            digest = hashlib.sha256(canonical.encode()).hexdigest()
            key = msg.request_id or digest
            if key in lease.requests:
                job = lease.jobs[lease.requests[key]]
                if job.digest != digest:
                    raise Rejected(409, "request_id already used with a different payload")
                return public(job)
            if len(lease.jobs) >= 32 or self.queue.full():
                raise Rejected(429, "Job capacity reached")
            try:
                if action == "revise":
                    parent = lease.jobs.get(msg.source_job)
                    name = f"part{msg.part}.SLDPRT"
                    if not parent or parent.state != "done" or name not in parent.result["files"]:
                        raise Rejected(404, "No completed source part in this session")
                    if not hmac.compare_digest(
                        parent.result["files"][name]["sha256"], msg.source_sha256
                    ):
                        raise Rejected(409, "Stale source part digest")
                    spec = compile_revision(msg, parent.result)
                else:
                    spec = compile_plan(msg)
            except ValidationError:
                raise
            except ValueError as e:
                raise Rejected(422, str(e)[:256]) from e
            job = Job(secrets.token_hex(16), digest, spec)
            self.audit(
                "submitted",
                job=job.job,
                digest=digest,
                operation=action,
                source_job=getattr(msg, "source_job", None),
            )
            lease.jobs[job.job] = job
            lease.requests[key] = job.job
            self.queue.put_nowait(job)
            return public(job)
        job = lease.jobs.get(msg.job)
        if not job:
            raise Rejected(404, "Unknown job")
        if action == "cancel" and job.state not in TERMINAL:
            job.cancel.set()
            job.state = "cancelled" if job.state == "queued" else "cancelling"
        if action != "download":
            return public(job)
        if job.state != "done" or msg.name not in job.result["files"]:
            raise Rejected(404, "No such completed artifact")
        info = job.result["files"][msg.name]
        if msg.offset >= info["bytes"]:
            raise Rejected(416, "Offset exceeds artifact size")
        folder = self.root / job.job
        path = folder / msg.name
        try:
            if path.is_symlink() or path.resolve() != path or path.stat().st_size != info["bytes"]:
                raise Rejected(409, "Artifact has changed")
            with path.open("rb") as stream:
                stream.seek(msg.offset)
                block = stream.read(CHUNK)
        except OSError as exc:
            raise Rejected(409, "Artifact unavailable") from exc
        end = msg.offset + len(block)
        return {
            **info,
            "name": msg.name,
            "base64": base64.b64encode(block).decode(),
            "chunk_sha256": hashlib.sha256(block).hexdigest(),
            "offset": msg.offset,
            "next_offset": end if end < info["bytes"] else None,
        }

    async def handle(self, req: Request):
        action = req.path_params["action"]
        try:
            supplied = req.headers.get("authorization", "").encode("latin1")
            if not hmac.compare_digest(supplied, f"Bearer {self.token}".encode()):
                raise Rejected(401, "Invalid bridge credentials")
            if req.headers.get("origin") is not None:
                raise Rejected(403, "Browser requests are not supported")
            if action not in MESSAGES:
                raise Rejected(404, "Unknown action")
            if req.headers.get("content-type", "").split(";")[0] != "application/json":
                raise Rejected(415, "Use application/json")
            body = bytearray()
            async with asyncio.timeout(12):
                async for part in req.stream():
                    if len(body) + len(part) > MAX_REQUEST:
                        raise Rejected(413, "Request too large")
                    body.extend(part)
            msg = MESSAGES[action].model_validate_json(body)
            self.audit(action, job=getattr(msg, "job", None))
            return JSONResponse(self.dispatch(action, msg), headers={"Cache-Control": "no-store"})
        except Rejected as exc:
            self.audit("rejected", code=exc.code)
            return JSONResponse({"error": str(exc)}, status_code=exc.code)
        except (ValueError, TypeError, ArithmeticError, RecursionError, SyntaxError, TimeoutError):
            self.audit("rejected", code=422)
            return JSONResponse({"error": "Invalid bridge message or CAD-IR"}, status_code=422)

    def app(self):
        @asynccontextmanager
        async def lifespan(_):
            task = asyncio.create_task(self.serve())
            try:
                yield
            finally:
                for lease in self.sessions.values():
                    for job in lease.jobs.values():
                        job.cancel.set()
                await self.queue.put(None)
                await task
                for token in list(self.sessions):
                    self.close(token)

        return Starlette(
            routes=[Route("/v1/{action}", self.handle, methods=["POST"])], lifespan=lifespan
        )
