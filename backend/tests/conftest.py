import stat
import sys
import textwrap
from pathlib import Path

import pytest

from app.config_loader import DEFAULT_CONFIG_PATH, load_config
from app.storage.artifact_store import ArtifactStore


@pytest.fixture
def config():
    return load_config(DEFAULT_CONFIG_PATH)


@pytest.fixture
def store(tmp_path):
    return ArtifactStore(tmp_path / "runs")


@pytest.fixture
def repo(tmp_path):
    d = tmp_path / "repo"
    d.mkdir()
    (d / "README.md").write_text("# sample\n", encoding="utf-8")
    return d


@pytest.fixture
def make_fake_cli(tmp_path):
    """stdout 에 미리 정한 줄을 출력하고, 받은 argv·stdin 을 기록하는 가짜 CLI 를 만든다."""

    def _make(name: str, body: str) -> tuple[Path, Path]:
        script = tmp_path / name
        log = tmp_path / f"{name}.calls"
        script.write_text(
            f"#!{sys.executable}\n"
            "import json, sys, os, time\n"
            f"LOG = {str(log)!r}\n"
            "prompt = sys.stdin.read()\n"
            "open(LOG, 'w').write(json.dumps({'argv': sys.argv[1:], 'prompt': prompt, 'cwd': os.getcwd()}))\n"
            + textwrap.dedent(body),
            encoding="utf-8",
        )
        script.chmod(script.stat().st_mode | stat.S_IEXEC)
        return script, log

    return _make
