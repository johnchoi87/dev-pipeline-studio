"""설계서 안의 그림(```mermaid 다이어그램, ```mockup 화면 시안) 점검.

그림은 산출물 화면에서 렌더링된다. 여기서는 렌더링하지 않고, 흔한 실수만 찾아 경고로 남긴다
(반려 판정은 게이트의 몫).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_BLOCK = re.compile(r"^```(?P<lang>mermaid|mockup)[^\n]*\n(?P<body>.*?)^```\s*$", re.M | re.S)
MERMAID_TYPES = (
    "flowchart",
    "graph",
    "sequenceDiagram",
    "classDiagram",
    "erDiagram",
    "stateDiagram",
    "stateDiagram-v2",
    "gantt",
    "journey",
    "pie",
    "mindmap",
    "timeline",
    "C4Context",
    "C4Container",
    "C4Component",
    "architecture-beta",
)
_UNSAFE = [
    (re.compile(r"<script\b", re.I), "<script>"),
    (re.compile(r"\son[a-z]+\s*=", re.I), "이벤트 속성(on…=)"),
    (re.compile(r"""(?:src|href)\s*=\s*["']?\s*(?:https?:)?//""", re.I), "외부 URL"),
    (re.compile(r"""url\(\s*["']?\s*(?:https?:)?//""", re.I), "외부 URL"),
    (re.compile(r"@import\b", re.I), "@import"),
]


@dataclass
class DrawingReport:
    diagrams: int = 0
    mockups: int = 0
    warnings: list[str] = field(default_factory=list)


def inspect_drawings(content: str) -> DrawingReport:
    report = DrawingReport()
    for m in _BLOCK.finditer(content):
        body = m.group("body")
        if m.group("lang") == "mermaid":
            report.diagrams += 1
            first = next((ln.strip() for ln in body.splitlines() if ln.strip() and not ln.strip().startswith("%%")), "")
            kind = first.split()[0] if first else ""
            if kind not in MERMAID_TYPES:
                shown = kind or "(비어 있음)"
                report.warnings.append(
                    f"다이어그램 {report.diagrams}: 알 수 없는 Mermaid 유형 '{shown}' — 그려지지 않을 수 있음"
                )
        else:
            report.mockups += 1
            if not re.search(r"<[a-zA-Z]", body):
                report.warnings.append(f"화면 시안 {report.mockups}: HTML 이 아닙니다.")
            found = sorted({label for pattern, label in _UNSAFE if pattern.search(body)})
            if found:
                report.warnings.append(
                    f"화면 시안 {report.mockups}: {', '.join(found)} 포함 — 화면에서는 차단되어 보이지 않습니다."
                )
    return report
