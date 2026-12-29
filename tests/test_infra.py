"""Infrastructure validation tests for Step Functions ASL (and CloudFormation template)."""

from __future__ import annotations

import json
from pathlib import Path

import yaml

INFRA_DIR = Path(__file__).resolve().parent.parent / "infra"
ASL_PATH = INFRA_DIR / "state_machine.asl.json"
TEMPLATE_PATH = INFRA_DIR / "template.yaml"


class _CfnYamlLoader(yaml.SafeLoader):
    """SafeLoader subclass that preserves AWS CloudFormation intrinsic tags (!Ref, !Sub, !GetAtt, etc.)."""


def _construct_cfn_tag(loader: yaml.SafeLoader, tag_suffix: str, node: yaml.Node):
    if isinstance(node, yaml.ScalarNode):
        return {f"!{tag_suffix}": loader.construct_scalar(node)}
    if isinstance(node, yaml.SequenceNode):
        return {f"!{tag_suffix}": loader.construct_sequence(node)}
    if isinstance(node, yaml.MappingNode):
        return {f"!{tag_suffix}": loader.construct_mapping(node)}
    return None


_CfnYamlLoader.add_multi_constructor("!", _construct_cfn_tag)


def _load_template() -> dict:
    return yaml.load(TEMPLATE_PATH.read_text(encoding="utf-8"), Loader=_CfnYamlLoader)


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


def test_cfn_template_learner_lab_compliance_zero_iam_resources() -> None:
    tpl = _load_template()
    resources = tpl["Resources"]

    # Lock exact logical resource count (24 total: 23 unconditional + 1 conditional SNS subscription)
    assert len(resources) == 24, f"Expected 24 logical CFN resources, found {len(resources)}"

    # Learner Lab strictly prohibits creating IAM users, groups, or roles
    iam_resources = [k for k, v in resources.items() if str(v.get("Type", "")).startswith("AWS::IAM::")]
    assert iam_resources == [], f"Forbidden IAM resource(s) found: {iam_resources}"

    # Every Lambda and Step Functions StateMachine must reuse existing LabRole
    for name, res in resources.items():
        rtype = res["Type"]
        props = res["Properties"]
        if rtype == "AWS::Lambda::Function":
            assert "role/LabRole" in str(props["Role"]), f"{name} must use LabRole"
        elif rtype == "AWS::StepFunctions::StateMachine":
            assert "role/LabRole" in str(props["RoleArn"]), f"{name} must use LabRole"


def test_cfn_template_security_s3_dynamodb_ssm_and_no_circular_ref() -> None:
    resources = _load_template()["Resources"]

    for bucket_logical in ("InputBucket", "ReportsBucket"):
        props = resources[bucket_logical]["Properties"]
        pab = props["PublicAccessBlockConfiguration"]
        assert all(pab.values()) is True
        enc = props["BucketEncryption"]["ServerSideEncryptionConfiguration"][0]
        assert enc["ServerSideEncryptionByDefault"]["SSEAlgorithm"] == "AES256"
        assert props["LifecycleConfiguration"]["Rules"][0]["ExpirationInDays"] == 30

    # InputBucket must depend on TriggerLambdaPermission, whose SourceArn uses deterministic !Sub
    assert resources["InputBucket"]["DependsOn"] == "TriggerLambdaPermission"
    perm_props = resources["TriggerLambdaPermission"]["Properties"]
    assert perm_props["Principal"] == "s3.amazonaws.com"
    assert "!Sub" in perm_props["SourceArn"]

    # DynamoDB tables must be On-Demand and encrypted
    for tbl_logical, expected_name in (
        ("ValidRecordsTable", "csv_valid_records"),
        ("ValidationJobsTable", "csv_validation_jobs"),
    ):
        props = resources[tbl_logical]["Properties"]
        assert props["TableName"] == expected_name
        assert props["BillingMode"] == "PAY_PER_REQUEST"
        assert props["SSESpecification"]["SSEEnabled"] is True

    # SSM parameters must use free Standard Tier
    for param_logical in ("MaxFileSizeParam", "MaxHtmlErrorRowsParam"):
        props = resources[param_logical]["Properties"]
        assert props["Tier"] == "Standard"
        assert props["Type"] == "String"


def test_cfn_template_monitoring_logs_alarms_dashboard_and_mandatory_tags() -> None:
    resources = _load_template()["Resources"]

    # 7-day log retention on all 3 Lambda LogGroups
    for lg in ("ValidatorLogGroup", "LoaderLogGroup", "TriggerLogGroup"):
        assert resources[lg]["Properties"]["RetentionInDays"] == 7

    # 3 CloudWatch alarms wired to SNS ResultsTopic
    for alarm in ("ValidatorErrorsAlarm", "LoaderErrorsAlarm", "StepFunctionsFailedAlarm"):
        props = resources[alarm]["Properties"]
        assert props["AlarmActions"] == [{"!Ref": "ResultsTopic"}]

    # CloudWatch DashboardBody must be valid JSON with 4 widgets
    body_sub = resources["PipelineDashboard"]["Properties"]["DashboardBody"]["!Sub"]
    dashboard = json.loads(body_sub)
    assert len(dashboard["widgets"]) == 4

    # Mandatory 4 tag keys on every tagged resource
    required_tags = {"Project", "Owner", "Course", "Environment"}
    tagged_resources = [k for k, v in resources.items() if "Tags" in v.get("Properties", {})]
    assert len(tagged_resources) >= 14
    for name in tagged_resources:
        tags = resources[name]["Properties"]["Tags"]
        if isinstance(tags, dict):
            keys = set(tags.keys())
        else:
            keys = {item["Key"] for item in tags}
        assert required_tags.issubset(keys), f"{name} missing required tags: {required_tags - keys}"


def test_cfn_template_and_asl_tuned_for_45mb_load() -> None:
    resources = _load_template()["Resources"]
    states = _load_asl()["States"]

    val_props = resources["ValidateFunction"]["Properties"]
    assert val_props["MemorySize"] == 1024
    assert val_props["Timeout"] == 300

    load_props = resources["LoadFunction"]["Properties"]
    assert load_props["MemorySize"] == 3008
    assert load_props["Timeout"] == 900
    assert load_props["Environment"]["Variables"]["LOADER_MAX_WORKERS"] == "64"

    trig_props = resources["TriggerFunction"]["Properties"]
    assert trig_props["MemorySize"] == 256
    assert trig_props["Timeout"] == 30

    assert states["ValidateCSV"]["TimeoutSeconds"] == 330
    assert states["LoadValidData"]["TimeoutSeconds"] == 900


