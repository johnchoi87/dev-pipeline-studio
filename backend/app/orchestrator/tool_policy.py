"""allowed_tools(파이프라인 추상 도구명) → 각 CLI 권한 옵션 매핑 (SPEC.md FR-5 권한 매핑).

추상 도구명이 아닌 값은 CLI 고유 도구명으로 보고 그대로 전달한다 (예: "Bash(make lint:*)").
"""

from __future__ import annotations

from typing import Literal

CLAUDE_TOOL_MAP: dict[str, list[str]] = {
    "repo_read": ["Read", "Glob"],
    "file_search": ["Grep", "Glob"],
    "file_write": ["Edit", "Write"],
    "git_diff": ["Bash(git diff:*)", "Bash(git log:*)", "Bash(git show:*)"],
    "git_status": ["Bash(git status:*)", "Bash(git branch:*)"],
    "semgrep_scan": ["Bash(semgrep:*)"],
    "shell_test_runner": ["Bash(pytest:*)", "Bash(python -m pytest:*)", "Bash(npm test:*)"],
}

# 파일을 수정할 수 있는 추상 도구. 하나라도 있으면 쓰기 허용 단계로 본다.
WRITE_TOOLS = {"file_write"}

CodexSandbox = Literal["read-only", "workspace-write"]


def claude_allowed_tools(allowed_tools: list[str]) -> list[str]:
    out: list[str] = []
    for tool in allowed_tools:
        for native in CLAUDE_TOOL_MAP.get(tool, [tool]):
            if native not in out:
                out.append(native)
    return out


CLAUDE_WRITE_NATIVE = ["Edit", "Write", "NotebookEdit"]
# 저장소 밖을 찾아보는 도구. allowed_tools 에 직접 넣지 않으면 막는다 (세션 시간·토큰 낭비 방지).
CLAUDE_WEB_TOOLS = ["WebSearch", "WebFetch"]


def claude_disallowed_tools(allowed_tools: list[str]) -> list[str]:
    """허용 목록만으로는 사용자 설정의 allow 규칙이나 자동 허용(읽기 명령)을 막을 수 없으므로,
    단계 권한 밖의 위험 도구를 명시적으로 거부한다 (deny 가 allow 보다 우선)."""
    native = claude_allowed_tools(allowed_tools)
    deny: list[str] = [t for t in CLAUDE_WEB_TOOLS if t not in native]
    if not is_write_stage(allowed_tools):
        deny += CLAUDE_WRITE_NATIVE
    if not any(t == "Bash" or t.startswith("Bash(") for t in native):
        deny.append("Bash")
    return deny


def is_write_stage(allowed_tools: list[str]) -> bool:
    return any(t in WRITE_TOOLS for t in allowed_tools)


def codex_sandbox(allowed_tools: list[str]) -> CodexSandbox:
    return "workspace-write" if is_write_stage(allowed_tools) else "read-only"
