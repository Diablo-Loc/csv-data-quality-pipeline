"""Unit tests for TriggerLambda (S3 guardrails <= 50 MB, URL decoding, Step Functions idempotency)."""

from __future__ import annotations

import json

from botocore.exceptions import ClientError

from src.trigger import handler as trigger_handler
from src.trigger.handler import build_deterministic_ids, validate_upload_metadata


def _make_s3_event(records: list[tuple[str, str, int, str]]) -> dict:
    return {
        "Records": [
            {
                "s3": {
                    "bucket": {"name": bucket},
                    "object": {"key": key, "size": size, "eTag": etag},
                }
            }
            for bucket, key, size, etag in records
        ]
    }


def test_deterministic_ids_same_for_redelivery_different_for_new_etag() -> None:
    job1, exec1 = build_deterministic_ids("input-b", "uploads/students.csv", '"abc123"')
    job2, exec2 = build_deterministic_ids("input-b", "uploads/students.csv", "abc123")
    job3, exec3 = build_deterministic_ids("input-b", "uploads/students.csv", "def456")

    assert job1 == job2
    assert exec1 == exec2
    assert len(exec1) <= 80
    assert job1 != job3
    assert exec1 != exec3


def test_validate_upload_metadata_guardrails() -> None:
    limit_50mb = 50 * 1024 * 1024

    assert validate_upload_metadata("uploads/students.csv", 1024, limit_50mb) == (True, None)
    assert validate_upload_metadata("uploads/exact_50mb.CSV", limit_50mb, limit_50mb) == (True, None)

    ok_over, reason_over = validate_upload_metadata("uploads/huge.csv", limit_50mb + 1, limit_50mb)
    assert ok_over is False
    assert "FILE_TOO_LARGE" in (reason_over or "")

    ok_ext, reason_ext = validate_upload_metadata("uploads/image.png", 500, limit_50mb)
    assert ok_ext is False
    assert "INVALID_EXTENSION" in (reason_ext or "")

    ok_prefix, reason_prefix = validate_upload_metadata("reports/report.csv", 500, limit_50mb)
    assert ok_prefix is False
    assert "INVALID_PREFIX" in (reason_prefix or "")

    ok_empty, reason_empty = validate_upload_metadata("uploads/empty.csv", 0, limit_50mb)
    assert ok_empty is False
    assert "EMPTY_FILE" in (reason_empty or "")

    ok_dir, reason_dir = validate_upload_metadata("uploads/", 0, limit_50mb)
    assert ok_dir is False
    assert reason_dir == "FOLDER_MARKER"


def test_trigger_handler_starts_workflow_decodes_key_and_handles_duplicates(monkeypatch) -> None:
    started_calls: list[dict] = []
    seen_names: set[str] = set()
    rejected_metrics: list[dict] = []

    class FakeSSM:
        def get_parameter(self, Name: str) -> dict:
            return {"Parameter": {"Value": "50"}}

    class FakeS3:
        def head_object(self, Bucket: str, Key: str) -> dict:
            return {"ContentLength": 100, "ETag": '"head-etag"'}

    class FakeSFN:
        def start_execution(self, stateMachineArn: str, name: str, input: str) -> dict:
            if name in seen_names:
                raise ClientError(
                    {"Error": {"Code": "ExecutionAlreadyExists", "Message": "Already exists"}},
                    "StartExecution",
                )
            seen_names.add(name)
            started_calls.append({"arn": stateMachineArn, "name": name, "input": json.loads(input)})
            return {"executionArn": f"{stateMachineArn}:exec:{name}"}

    class FakeCW:
        def put_metric_data(self, Namespace: str, MetricData: list[dict]) -> None:
            rejected_metrics.extend(MetricData)

    def fake_client(service_name: str):
        return {"ssm": FakeSSM(), "s3": FakeS3(), "stepfunctions": FakeSFN(), "cloudwatch": FakeCW()}[
            service_name
        ]

    monkeypatch.setattr(trigger_handler.boto3, "client", fake_client)
    monkeypatch.setenv("STATE_MACHINE_ARN", "arn:aws:states:us-east-1:297429540688:stateMachine:csv-pipeline")
    monkeypatch.setenv("REPORTS_BUCKET", "csv-val-reports-297429540688-us-east-1")

    s3_event = _make_s3_event(
        [
            # Valid URL-encoded Vietnamese key
            ("csv-val-input", "uploads/sinh+vi%C3%AAn+2026.csv", 2048, "etag-1"),
            # Exact S3 duplicate redelivery of the same upload -> should skip idempotently
            ("csv-val-input", "uploads/sinh+vi%C3%AAn+2026.csv", 2048, "etag-1"),
            # Oversized (> 50 MB) -> should reject without calling Step Functions
            ("csv-val-input", "uploads/too_big.csv", 50 * 1024 * 1024 + 10, "etag-big"),
            # Wrong extension -> should reject
            ("csv-val-input", "uploads/readme.txt", 100, "etag-txt"),
        ]
    )

    result = trigger_handler.lambda_handler(s3_event)

    assert len(result["started"]) == 1
    assert len(result["skipped_duplicate"]) == 1
    assert len(result["rejected"]) == 2
    assert len(started_calls) == 1
    assert started_calls[0]["input"]["key"] == "uploads/sinh viên 2026.csv"
    assert started_calls[0]["input"]["size_bytes"] == 2048
    assert started_calls[0]["input"]["reports_bucket"] == "csv-val-reports-297429540688-us-east-1"
    assert rejected_metrics[0]["MetricName"] == "RejectedUploads"
    assert rejected_metrics[0]["Value"] == 2.0


def test_trigger_handler_ssm_fallback_to_50mb(monkeypatch) -> None:
    class BrokenSSM:
        def get_parameter(self, Name: str) -> dict:
            raise ClientError({"Error": {"Code": "ParameterNotFound", "Message": "Missing"}}, "GetParameter")

    class FakeS3:
        pass

    class FakeSFN:
        def start_execution(self, **kwargs) -> dict:
            return {"executionArn": "arn:exec:ok"}

    class FakeCW:
        def put_metric_data(self, **kwargs) -> None:
            pass

    monkeypatch.setattr(
        trigger_handler.boto3,
        "client",
        lambda name: {"ssm": BrokenSSM(), "s3": FakeS3(), "stepfunctions": FakeSFN(), "cloudwatch": FakeCW()}[
            name
        ],
    )
    monkeypatch.setenv("STATE_MACHINE_ARN", "arn:aws:states:us-east-1:297429540688:stateMachine:csv-pipeline")
    monkeypatch.setenv("REPORTS_BUCKET", "csv-val-reports")

    res = trigger_handler.lambda_handler(
        _make_s3_event([("csv-val-input", "uploads/ok.csv", 1024, "etag-ok")])
    )
    assert len(res["started"]) == 1
