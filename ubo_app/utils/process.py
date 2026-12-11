"""Safe asyncio subprocess execution helpers."""

from __future__ import annotations

import asyncio
import contextlib
import os
import subprocess


async def run_subprocess(
    *args: str | os.PathLike[str],
    timeout: float | None = None,  # noqa: ASYNC109
    stdin: int | None = asyncio.subprocess.DEVNULL,
    stdout: int | None = asyncio.subprocess.PIPE,
    stderr: int | None = asyncio.subprocess.PIPE,
    check: bool = False,
) -> tuple[int, bytes, bytes]:
    """Run a subprocess using ``communicate()`` with safe timeout cleanup.

    Avoids ``PIPE`` + ``wait()`` deadlocks, ensures timed-out children are
    killed and reaped, and raises ``subprocess.CalledProcessError`` when
    ``check=True`` and the exit code is non-zero.
    """
    process = await asyncio.create_subprocess_exec(
        *args,
        stdin=stdin,
        stdout=stdout,
        stderr=stderr,
    )
    try:
        stdout_bytes, stderr_bytes = await asyncio.wait_for(
            process.communicate(),
            timeout=timeout,
        )
    except TimeoutError:
        with contextlib.suppress(ProcessLookupError):
            process.kill()
        await process.wait()
        raise

    returncode = process.returncode if process.returncode is not None else -1
    out = stdout_bytes or b''
    err = stderr_bytes or b''
    if check and returncode != 0:
        raise subprocess.CalledProcessError(
            returncode,
            [os.fspath(arg) for arg in args],
            output=out,
            stderr=err,
        )
    return returncode, out, err
