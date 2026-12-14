import copy
import json

import pytest

from app.config_loader import DEFAULT_CONFIG_PATH, ConfigValidationError, save_config, validate_config


@pytest.fixture
def raw():
    return json.loads(DEFAULT_CONFIG_PATH.read_text(encoding="utf-8"))


def errors_of(raw):
    with pytest.raises(ConfigValidationError) as exc:
        validate_config(raw)
    return " | ".join(exc.value.errors)


def test_default_config_is_valid(raw):
    cfg = validate_config(raw)
    assert [s.id for s in cfg.sorted_stages()] == ["analysis", "design", "dev", "review", "verify", "pr"]
    assert cfg.stage("dev").runner == "claude_code"  # Codex 는 기본으로 꺼 둠 (DEVAGENT_ENABLE_CODEX)
    assert cfg.stage("analysis").runner is None
    assert cfg.stage("analysis").timeout_sec == 900


def test_rule1_empty_stages(raw):
    raw["stages"] = []
    assert "[규칙 1]" in errors_of(raw)


def test_rule2_duplicate_id_and_order(raw):
    raw["stages"][1]["id"] = "analysis"
    raw["stages"][2]["order"] = 1
    msg = errors_of(raw)
    assert "단계 id 'analysis'" in msg and "order 1" in msg


def test_rule3_missing_and_unknown_target(raw):
    r1 = copy.deepcopy(raw)
    del r1["stages"][3]["gate"]["on_reject_target_stage_id"]
    assert "[규칙 3]" in errors_of(r1)
    r2 = copy.deepcopy(raw)
    r2["stages"][3]["gate"]["on_reject_target_stage_id"] = "nope"
    assert "'nope' 단계가 존재하지 않습니다" in errors_of(r2)


def test_rule4_forward_loopback_rejected(raw):
    raw["stages"][3]["gate"]["on_reject_target_stage_id"] = "pr"
    assert "[규칙 4]" in errors_of(raw)


def test_self_loopback_allowed(raw):
    raw["stages"][3]["gate"]["on_reject_target_stage_id"] = "review"
    validate_config(raw)


def test_rule5_invalid_runner(raw):
    raw["stages"][0]["runner"] = "gpt"
    assert "runner" in errors_of(raw)


def test_unknown_field_rejected(raw):
    raw["stages"][0]["agentRole"] = "typo"
    assert "agentRole" in errors_of(raw)


def test_save_roundtrip_and_invalid_not_written(raw, tmp_path):
    path = tmp_path / "cfg.json"
    save_config(raw, path)
    assert validate_config(json.loads(path.read_text(encoding="utf-8"))).pipeline_id == raw["pipeline_id"]
    before = path.read_text(encoding="utf-8")
    bad = copy.deepcopy(raw)
    bad["stages"] = []
    with pytest.raises(ConfigValidationError):
        save_config(bad, path)
    assert path.read_text(encoding="utf-8") == before
