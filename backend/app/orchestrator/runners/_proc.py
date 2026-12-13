"""CLI 실행기 공용 하위 프로세스 유틸: 표준출력 줄 단위 스트리밍 + 타임아웃 시 프로세스 그룹 종료."""

from __future__ import annotations

import asyncio
import os
import signal
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path

from ..runner import RunnerError, RunnerTimeout

# stream-json 한 줄에 파일 내용이 통째로 들어올 수 있어 기본 64KB 제한을 늘린다.
_LINE_LIMIT = 32 * 1024 * 1024


@dataclass
class ProcResult:
    exit_code: int
    stderr_tail: str


def _kill_group(proc: asyncio.subprocess.Process) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        try:
            proc.kill()
        except ProcessLookupError:
            pass


async def run_streaming(
    cmd: list[str],
    *,
    cwd: Path,
    stdin_text: str,
    timeout_sec: float,
    on_line: Callable[[str], Awaitable[None]],
    env: dict[str, str] | None = None,
) -> ProcResult:
    """cmd 를 실행하고 stdout 각 줄마다 on_line 을 호출한다.

    - 프롬프트는 argv 가 아닌 stdin 으로 전달한다 (길이 제한·ps 노출 회피).
    - 새 프로세스 그룹으로 실행해, 타임아웃 시 CLI 가 띄운 자식 프로세스까지 함께 종료한다.
    """
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=str(cwd),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env={**os.environ, **(env or {})},
            limit=_LINE_LIMIT,
            start_new_session=True,
        )
    except FileNotFoundError as exc:
        raise RunnerError(f"실행 파일을 찾을 수 없습니다: {cmd[0]} ({exc})") from None

    stderr_chunks: list[bytes] = []

    async def feed_stdin() -> None:
        assert proc.stdin is not None
        try:
            proc.stdin.write(stdin_text.encode())
            await proc.stdin.drain()
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            proc.stdin.close()

    async def read_stdout() -> None:
        assert proc.stdout is not None
        async for raw in proc.stdout:
            line = raw.decode(errors="replace").rstrip("\n")
            if line:
                await on_line(line)

    async def read_stderr() -> None:
        assert proc.stderr is not None
        async for raw in proc.stderr:
            stderr_chunks.append(raw)
            if len(stderr_chunks) > 200:
                del stderr_chunks[:100]

    async def drive() -> int:
        await asyncio.gather(feed_stdin(), read_stdout(), read_stderr())
        return await proc.wait()

    try:
        code = await asyncio.wait_for(drive(), timeout=timeout_sec)
    except TimeoutError:
        _kill_group(proc)
        await proc.wait()
        raise RunnerTimeout(f"{Path(cmd[0]).name} 실행이 {timeout_sec:.0f}초를 초과해 중단했습니다.") from None
    except asyncio.CancelledError:
        _kill_group(proc)
        raise

    tail = b"".join(stderr_chunks).decode(errors="replace")[-4000:]
    return ProcResult(exit_code=code, stderr_tail=tail)
