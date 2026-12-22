"""Infrastructure validation tests for Step Functions ASL (and CloudFormation template)."""

from __future__ import annotations

import json
from pathlib import Path

INFRA_DIR = Path(__file__).resolve().parent.parent / "infra"
ASL_PATH = INFRA_DIR / "state_machine.asl.json"


def _load_asl() -> dict:
    return json.loads(ASL_PATH.read_text(encoding="utf-8"))


def test_asl_is_valid_json_with_required_states() -> None:
    asl = _load_asl()
    assert asl["StartAt"] == "ValidateCSV"

    states = asl["States"]
    expected_states = {
        "ValidateCSV",
        "HasValidRecords",
        "LoadValidData",
        "SkipLoad",
        "PublishResult",
        "PublishFailure",
        "PipelineFailed",
    }
    assert expected_states.issubset(states.keys())


def test_asl_task_states_have_bounded_retry_and_catch_to_failure() -> None:
    states = _load_asl()["States"]

    for task_name, expected_resource in (
        ("ValidateCSV", "${ValidateLambdaArn}"),
        ("LoadValidData", "${LoadLambdaArn}"),
    ):
        task = states[task_name]
        assert task["Type"] == "Task"
        assert task["Resource"] == expected_resource

        retries = task.get("Retry", [])
        assert len(retries) >= 1
        assert retries[0]["MaxAttempts"] <= 3

        catches = task.get("Catch", [])
        assert len(catches) >= 1
        assert catches[0]["Next"] == "PublishFailure"
        assert catches[0]["ResultPath"] == "$.error_info"


def test_asl_choice_branches_to_load_or_skip() -> None:
    choice = _load_asl()["States"]["HasValidRecords"]
    assert choice["Type"] == "Choice"
    assert choice["Default"] == "SkipLoad"

    rule = choice["Choices"][0]
    assert rule["Next"] == "LoadValidData"
    conditions = rule["And"]
    assert {"Variable": "$.schema_valid", "BooleanEquals": True} in conditions
    assert {"Variable": "$.valid_count", "NumericGreaterThan": 0} in conditions


def test_asl_skip_load_normalizes_counts_and_sns_states_target_topic() -> None:
    states = _load_asl()["States"]

    skip = states["SkipLoad"]
    assert skip["Type"] == "Pass"
    assert skip["Next"] == "PublishResult"
    assert skip["Parameters"]["written_count"] == 0
    assert skip["Parameters"]["skipped_existing_count"] == 0

    pub_ok = states["PublishResult"]
    assert pub_ok["Resource"] == "arn:aws:states:::sns:publish"
    assert pub_ok["Parameters"]["TopicArn"] == "${SnsTopicArn}"
    assert pub_ok["End"] is True

    pub_err = states["PublishFailure"]
    assert pub_err["Resource"] == "arn:aws:states:::sns:publish"
    assert pub_err["Parameters"]["TopicArn"] == "${SnsTopicArn}"
    assert pub_err["Next"] == "PipelineFailed"
    assert states["PipelineFailed"]["Type"] == "Fail"


def test_asl_transitions_valid_and_states_format_placeholders_match() -> None:
    asl = _load_asl()
    states = asl["States"]

    # Every Next / Default target must exist
    for name, state in states.items():
        if "Next" in state:
            assert state["Next"] in states, f"{name}.Next points to missing state"
        if "Default" in state:
            assert state["Default"] in states, f"{name}.Default points to missing state"
        for rule in state.get("Choices", []):
            assert rule["Next"] in states
        for catcher in state.get("Catch", []):
            assert catcher["Next"] in states

    # Every States.Format(...) call must have equal '{}' placeholders and arguments
    for state_name in ("PublishResult", "PublishFailure"):
        params = states[state_name]["Parameters"]
        for key in ("Subject.$", "Message.$"):
            expr = params[key]
            assert expr.startswith("States.Format('") and expr.endswith(")")
            body = expr[len("States.Format('") : -1]
            template_str, args_part = body.split("',", 1)
            placeholder_count = template_str.count("{}")
            arg_count = len([a.strip() for a in args_part.split(",") if a.strip()])
            assert placeholder_count == arg_count, f"{state_name}.{key}: {placeholder_count} != {arg_count}"

