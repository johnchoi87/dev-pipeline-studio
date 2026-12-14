"""설계서 그림(mermaid 다이어그램 · mockup 화면 시안) 점검과 설계 프롬프트."""

from app.config_loader import BACKEND_DIR
from app.orchestrator.drawings import inspect_drawings
from app.orchestrator.runners.mock_runner import MOCK_SCREEN, _design_doc

DOC = """# 설계서

```mermaid
flowchart LR
  a["화면"]:::changed --> b["API"]:::new
```

```mermaid
%% 주석
sequenceDiagram
  A->>B: 요청
```

```mockup
<div style="padding: 8px">목록 <span>신규</span></div>
```

```python
print("다른 코드 블록은 세지 않는다")
```
"""


def test_counts_and_clean_report():
    r = inspect_drawings(DOC)
    assert (r.diagrams, r.mockups, r.warnings) == (2, 1, [])


def test_warns_on_bad_mermaid_and_unsafe_mockup():
    doc = (
        "```mermaid\nflow LR\n  a --> b\n```\n\n"
        '```mockup\n<img src="https://example.com/a.png"><button onclick="x()">x</button><script>1</script>\n```\n\n'
        "```mockup\n그냥 글\n```\n"
    )
    r = inspect_drawings(doc)
    assert (r.diagrams, r.mockups) == (1, 2)
    assert "알 수 없는 Mermaid 유형 'flow'" in r.warnings[0]
    assert "<script>" in r.warnings[1] and "외부 URL" in r.warnings[1] and "이벤트 속성" in r.warnings[1]
    assert "HTML 이 아닙니다" in r.warnings[2]


def test_css_url_and_import_are_flagged():
    r = inspect_drawings(
        "```mockup\n<style>@import 'x.css'; div { background: url(//cdn/x.png) }</style><div></div>\n```\n"
    )
    assert "@import" in r.warnings[0] and "외부 URL" in r.warnings[0]


def test_mock_design_doc_has_clean_drawings(tmp_path):
    from app.config_loader import DEFAULT_CONFIG_PATH, load_config
    from app.orchestrator.runner import StageContext

    stage = load_config(DEFAULT_CONFIG_PATH).stage("design")
    ctx = StageContext(
        run_id="r", stage=stage, attempt=1, task_prompt="검색 추가", repo_path=tmp_path, prompt="", work_dir=tmp_path
    )
    doc = _design_doc(ctx)
    r = inspect_drawings(doc)
    assert r.diagrams == 2 and r.mockups == 1 and r.warnings == []
    assert MOCK_SCREEN in doc and "### 4.1 시스템 구성도" in doc and "### 4.2 화면 시안" in doc


def test_design_prompt_has_drawing_rules():
    text = (BACKEND_DIR / "prompts" / "02_design.md").read_text(encoding="utf-8")
    for needle in (
        "## 그림 작성 규칙",
        "```mermaid",
        "```mockup",
        "### 4.1 시스템 구성도",
        "### 4.2 화면 시안",
        ":::new",
    ):
        assert needle in text
    dev = (BACKEND_DIR / "prompts" / "03_dev.md").read_text(encoding="utf-8")
    assert "화면 시안(```mockup)" in dev


def test_markdown_preamble_is_trimmed():
    from app.orchestrator.stage_executor import normalize_content

    text = "탐색은 끝났고, 이제 설계서를 작성합니다.\n\n# 설계서: x\n\n## 1. 개요\n본문"
    assert normalize_content(text, "markdown") == "# 설계서: x\n\n## 1. 개요\n본문\n"
    assert normalize_content(text, "text").startswith("탐색은")  # Markdown 이 아니면 그대로
    fenced = "```bash\n# 주석\n```\n# 제목"  # 첫 '# ' 가 코드 블록 안이면 손대지 않음
    assert normalize_content(fenced, "markdown").startswith("```bash")
