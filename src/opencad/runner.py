"""Coarse process isolation keeps kernel faults and long calls out of the MCP loop."""

import asyncio
import json
import logging
import os
import shutil
import signal
import sys
import time
import uuid

import anyio

from .store import storage_root

slots = asyncio.Semaphore(max(1, min(2, int(os.getenv("OPENCAD_JOBS", "1")))))


async def run(action, data, ctx=None):
    started = time.perf_counter()
    request = json.dumps(dict(action=action, data=data), allow_nan=False).encode()
    if len(request) > 6500000:
        raise ValueError("request too large")
    async with slots:
        env = os.environ.copy()
        tag = uuid.uuid4().hex
        env["_OPENCAD_STAGE_TAG"] = tag
        for key in ("OPENCAD_HTTP_TOKEN", "OPENCAD_BRIDGE_TOKEN"):
            if action != "capabilities" or key == "OPENCAD_HTTP_TOKEN":
                env.pop(key, None)
        for key in (
            "OMP_NUM_THREADS",
            "VECLIB_MAXIMUM_THREADS",
            "OPENBLAS_NUM_THREADS",
            "NUMBA_NUM_THREADS",
        ):
            env[key] = "1"
        async with asyncio.timeout(max(1, min(int(os.getenv("OPENCAD_TIMEOUT", "300")), 1800))):
            if ctx:
                await ctx.report_progress(0, 1, "Starting")
            proc = await asyncio.create_subprocess_exec(
                sys.executable,
                "-m",
                "opencad.worker",
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                env=env,
                limit=32 << 20,
                start_new_session=os.name == "posix",
            )
            try:
                proc.stdin.write(request)
                await proc.stdin.drain()
                proc.stdin.close()
                result = None
                while line := await proc.stdout.readline():
                    msg = json.loads(line)
                    if "progress" in msg:
                        i, n, name = msg["progress"]
                        if ctx:
                            await ctx.report_progress((i + 1) / (n + 1), 1, name)
                    else:
                        result = msg
                if await proc.wait() or result is None:
                    raise RuntimeError("CAD worker terminated without a result")
                if ctx:
                    await ctx.report_progress(1, 1, "Finished")
                return result
            finally:
                with anyio.CancelScope(shield=True):
                    if proc.returncode is None:
                        try:
                            if os.name == "posix":
                                os.killpg(proc.pid, signal.SIGKILL)
                            else:
                                proc.kill()
                        except ProcessLookupError:
                            pass
                        await proc.communicate()
                    staging = storage_root() / (".stage-" + tag)
                    if staging.is_dir() and not staging.is_symlink():
                        shutil.rmtree(staging, ignore_errors=True)
                logging.getLogger(__name__).info("CAD %s %.3fs", action, time.perf_counter() - started)
