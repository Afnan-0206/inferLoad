"""Tests for InferLoad local FastAPI web console and REST API routes."""

from __future__ import annotations

import json
from pathlib import Path
import pytest
import httpx
from starlette.testclient import TestClient

from inferload.web import app, _jobs, ExperimentJobState, JobStatus


@pytest.fixture
def probe_transport(monkeypatch):
    """No web reachability test contacts an actual provider or local daemon."""
    def handler(request):
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "fixture-model"}]})
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": []})
        raise httpx.ConnectError("fixture unreachable", request=request)

    transport = httpx.MockTransport(handler)
    original = httpx.AsyncClient
    monkeypatch.setattr("inferload.web.httpx.AsyncClient",
                        lambda **kwargs: original(transport=transport, **kwargs))
    return transport


@pytest.fixture
def client(probe_transport) -> TestClient:
    return TestClient(app)


def test_web_health_endpoint(client: TestClient) -> None:
    resp = client.get("/api/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert "inferload_version" in data
    assert "environment" in data
    assert data["ollama"] == {"available": True, "models": ["fixture-model"]}
    assert "os_system" in data["environment"]


def test_web_index_serves_html(client: TestClient) -> None:
    resp = client.get("/")
    assert resp.status_code == 200
    assert "text/html" in resp.headers["content-type"]
    assert "InferLoad" in resp.text
    assert "Run a New Benchmark" in resp.text or "benchmark-form" in resp.text


def test_web_validate_valid_config(client: TestClient) -> None:
    payload = {
        "name": "test-sweep",
        "base_url": "http://127.0.0.1:11434/v1",
        "model": "qwen2.5:0.5b",
        "concurrency": [1, 2],
        "repetitions": 2,
        "requests_per_point": 3,
        "prompts": ["What is caching?"],
        "max_tokens": 16,
        "slo": {
            "max_ttft_p95_ms": 1000.0,
            "max_total_latency_p95_ms": 2500.0,
            "max_error_rate_pct": 1.0,
            "min_throughput_req_per_sec": 1.0,
        }
    }
    resp = client.post("/api/validate", json=payload)
    assert resp.status_code == 200
    data = resp.json()
    assert data["valid"] is True
    assert data["errors"] == []
    assert data["endpoint_reachable"] is True


def test_web_validate_invalid_config(client: TestClient) -> None:
    payload = {
        "base_url": "not-a-valid-url",
        "model": "",
        "concurrency": [0, -1],
        "requests_per_point": 0,
        "repetitions": 0,
        "prompts": ["   "],
    }
    resp = client.post("/api/validate", json=payload)
    assert resp.status_code == 200
    data = resp.json()
    assert data["valid"] is False
    assert len(data["errors"]) >= 4


def test_web_create_experiment_invalid_payload_rejected(client: TestClient) -> None:
    payload = {
        "base_url": "bad-url",
        "model": "",
        "concurrency": [],
    }
    resp = client.post("/api/experiments", json=payload)
    assert resp.status_code == 400


def test_web_experiment_status_not_found(client: TestClient) -> None:
    resp = client.get("/api/experiments/non-existent-job-id")
    assert resp.status_code == 404


def test_web_history_endpoint(client: TestClient) -> None:
    resp = client.get("/api/history")
    assert resp.status_code == 200
    history = resp.json()
    assert isinstance(history, list)
    if history:
        first = history[0]
        assert "experiment_id" in first
        assert "model" in first
        assert "concurrency_levels" in first


def test_web_artifact_path_traversal_safety(client: TestClient, tmp_path: Path) -> None:
    # Set up mock job state
    mock_job_id = "test-job-security"
    fake_exp_dir = tmp_path / "exp-sec-test"
    fake_exp_dir.mkdir(parents=True)
    (fake_exp_dir / "summary.json").write_text('{"test": true}', encoding="utf-8")

    _jobs[mock_job_id] = ExperimentJobState(
        job_id=mock_job_id,
        experiment_id="exp-sec-test",
        status=JobStatus.COMPLETED,
        artifacts_dir=str(fake_exp_dir),
    )

    # 1. Normal access to valid artifact
    valid_resp = client.get(f"/api/experiments/{mock_job_id}/artifacts/summary.json")
    assert valid_resp.status_code == 200
    assert valid_resp.json() == {"test": True}

    # 2. Path traversal attempt should fail with 403 or 404
    traversal_resp = client.get(f"/api/experiments/{mock_job_id}/artifacts/../../pyproject.toml")
    assert traversal_resp.status_code in [403, 404]

    # Clean up
    _jobs.pop(mock_job_id, None)


def test_web_report_endpoint(client: TestClient, tmp_path: Path) -> None:
    mock_job_id = "test-job-report"
    fake_exp_dir = tmp_path / "exp-report-test"
    fake_exp_dir.mkdir(parents=True)
    (fake_exp_dir / "report.md").write_text("# Test Report Content", encoding="utf-8")

    _jobs[mock_job_id] = ExperimentJobState(
        job_id=mock_job_id,
        experiment_id="exp-report-test",
        status=JobStatus.COMPLETED,
        artifacts_dir=str(fake_exp_dir),
    )

    resp = client.get(f"/api/experiments/{mock_job_id}/report")
    assert resp.status_code == 200
    assert resp.json()["report_markdown"] == "# Test Report Content"

    _jobs.pop(mock_job_id, None)


def test_web_logs_endpoint(client: TestClient) -> None:
    mock_job_id = "test-job-logs"
    _jobs[mock_job_id] = ExperimentJobState(
        job_id=mock_job_id,
        status=JobStatus.RUNNING,
        logs=["[12:00:00] Job started", "[12:00:01] Running trial [1/2]"],
    )

    resp = client.get(f"/api/experiments/{mock_job_id}/logs")
    assert resp.status_code == 200
    data = resp.json()
    assert data["job_id"] == mock_job_id
    assert len(data["logs"]) == 2
    assert "Job started" in data["logs"][0]

    _jobs.pop(mock_job_id, None)


def test_web_historical_report_resolution(client: TestClient) -> None:
    # Use existing historical experiment in results/ if present
    res_dir = Path("results")
    exp_dirs = [d for d in res_dir.iterdir() if d.is_dir() and d.name.startswith("experiment-") and (d / "report.md").is_file()]
    if exp_dirs:
        target_dir = exp_dirs[0].name
        resp = client.get(f"/api/experiments/historical-{target_dir}/report")
        assert resp.status_code == 200
        assert "report_markdown" in resp.json()


def test_web_auth_status_open_mode(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("INFERLOAD_AUTH_TOKEN", raising=False)
    resp = client.get("/api/auth/status")
    assert resp.status_code == 200
    data = resp.json()
    assert data["auth_required"] is False
    assert data["authenticated"] is True
    assert data["mode"] == "permissive"


def test_web_auth_enforcement_when_token_configured(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("INFERLOAD_AUTH_TOKEN", "enterprise-secret-key-123")

    # 1. Auth status without token
    resp = client.get("/api/auth/status")
    assert resp.status_code == 200
    assert resp.json()["auth_required"] is True
    assert resp.json()["authenticated"] is False

    # 2. Auth status with token
    resp_authed = client.get("/api/auth/status", headers={"Authorization": "Bearer enterprise-secret-key-123"})
    assert resp_authed.status_code == 200
    assert resp_authed.json()["authenticated"] is True

    # 3. Mutation endpoint rejected without token
    payload = {
        "base_url": "http://127.0.0.1:11434/v1",
        "model": "qwen2.5:0.5b",
        "concurrency": [1],
    }
    unauth_resp = client.post("/api/validate", json=payload)
    assert unauth_resp.status_code == 401

    # 4. Mutation endpoint allowed with token
    auth_resp = client.post(
        "/api/validate",
        json=payload,
        headers={"Authorization": "Bearer enterprise-secret-key-123"},
    )
    assert auth_resp.status_code == 200


def test_web_telemetry_test_endpoint_invalid_url(client: TestClient) -> None:
    resp = client.post("/api/telemetry/test", json={"metrics_url": "ftp://bad-url"})
    assert resp.status_code == 200
    assert resp.json()["valid"] is False


def test_web_experiment_sse_stream(client: TestClient) -> None:
    mock_job_id = "test-job-sse"
    _jobs[mock_job_id] = ExperimentJobState(
        job_id=mock_job_id,
        status=JobStatus.COMPLETED,
    )
    try:
        resp = client.get(f"/api/experiments/{mock_job_id}/stream")
        assert resp.status_code == 200
        assert "text/event-stream" in resp.headers["content-type"]
        assert "initial_state" in resp.text
    finally:
        _jobs.pop(mock_job_id, None)


def test_web_experiment_websocket(client: TestClient) -> None:
    mock_job_id = "test-job-ws"
    _jobs[mock_job_id] = ExperimentJobState(
        job_id=mock_job_id,
        status=JobStatus.COMPLETED,
    )
    try:
        with client.websocket_connect(f"/ws/experiments/{mock_job_id}") as websocket:
            data = websocket.receive_json()
            assert data["type"] == "initial_state"
            assert data["job"]["job_id"] == mock_job_id
    finally:
        _jobs.pop(mock_job_id, None)


def test_web_index_staged_workflow_and_semantics(client: TestClient) -> None:
    resp = client.get("/")
    assert resp.status_code == 200
    html = resp.text

    # Staged navigation
    assert "data-tab=\"tab-new\"" in html
    assert "data-tab=\"tab-running\"" in html
    assert "data-tab=\"tab-results\"" in html
    assert "data-tab=\"tab-reports\"" in html

    # Initial state correctness (honest empty state, no hardcoded capacity=8)
    assert "No benchmark run yet" in html
    assert "Configure a workload and run your first experiment" in html
    assert "id=\"hero-capacity-value\">—</span>" in html

    # Cloud demo & endpoint advisory
    assert "value=\"/mock/v1\"" in html
    assert "value=\"mock-llama3-8b\"" in html
    assert "Demo mode — runs against InferLoad's built-in test endpoint" in html
    assert "Local only" in html
    assert "Remote endpoint required" in html

    # Defensible client-observed semantics (no hype / over-attribution)
    assert "Directly indicates prefill queue depth" not in html
    assert "SRE-grade LLM inference capacity testing laboratory" not in html
    assert "client-observed" in html.lower()


def test_web_validate_relative_mock_endpoint(client: TestClient) -> None:
    payload = {
        "name": "mock-test",
        "base_url": "/mock/v1",
        "model": "mock-llama3-8b",
        "concurrency": [1, 2],
        "repetitions": 1,
        "requests_per_point": 2,
        "prompts": ["What is caching?"],
        "max_tokens": 16,
    }
    resp = client.post("/api/validate", json=payload)
    assert resp.status_code == 200
    data = resp.json()
    assert data["valid"] is True
    assert data["errors"] == []



def test_web_benchmark_number_defaults_satisfy_native_constraints(client: TestClient) -> None:
    """Keep the initial demo form submittable, including hidden advanced inputs."""
    from decimal import Decimal
    from html.parser import HTMLParser

    class BenchmarkNumberInputs(HTMLParser):
        def __init__(self) -> None:
            super().__init__()
            self.in_benchmark_form = False
            self.inputs: dict[str, dict[str, str | None]] = {}

        def handle_starttag(self, tag, attrs) -> None:
            attributes = dict(attrs)
            if tag == "form" and attributes.get("id") == "benchmark-form":
                self.in_benchmark_form = True
            if self.in_benchmark_form and tag == "input" and attributes.get("type") == "number":
                self.inputs[attributes["id"]] = attributes

        def handle_endtag(self, tag) -> None:
            if tag == "form":
                self.in_benchmark_form = False

    parser = BenchmarkNumberInputs()
    parser.feed(client.get("/").text)
    expected = {
        "slo-ttft": ("350", "1", "1"),
        "slo-latency": ("1500", "1", "1"),
        "slo-throughput": ("1.0", "0.1", "0.1"),
        "arrival-rate": ("2.0", "0.1", "0.1"),
    }
    for input_id, constraints in expected.items():
        attrs = parser.inputs[input_id]
        assert (attrs["value"], attrs["min"], attrs["step"]) == constraints
    for input_id, attrs in parser.inputs.items():
        if "value" not in attrs:
            continue
        value = Decimal(attrs["value"])
        minimum = Decimal(attrs.get("min", "0"))
        if "min" in attrs:
            assert value >= minimum, input_id
        if "max" in attrs:
            assert value <= Decimal(attrs["max"]), input_id
        if attrs.get("step") != "any":
            step = Decimal(attrs.get("step", "1"))
            base = minimum if "min" in attrs else value
            assert (value - base) % step == 0, input_id


def test_hosted_demo_refuses_external_target_before_network(client, monkeypatch):
    monkeypatch.setenv("INFERLOAD_DEMO_ONLY", "1")
    response = client.post("/api/validate", json={"base_url": "https://example.invalid/v1"})
    assert response.status_code == 200
    assert not response.json()["valid"]
    assert client.post("/api/experiments", json={"base_url": "https://example.invalid/v1"}).status_code == 400
    assert client.post("/api/telemetry/test", json={"metrics_url": "https://example.invalid"}).status_code == 403
    assert client.get("/api/history", params={"results_dir": ".."}).status_code == 403


def test_web_duplicate_concurrency_and_invalid_open_loop(client):
    response = client.post("/api/validate", json={"concurrency": [1, 1], "arrival_mode": "rate", "requests_per_second": 0})
    assert not response.json()["valid"]
    assert len(response.json()["errors"]) >= 2


def test_web_config_preserves_zero_and_canonical_fields():
    from inferload.web import WebBenchmarkRequest, build_experiment_config
    req = WebBenchmarkRequest(base_url="http://localhost:8000/mock/v1", model="family/model",
                              name="family/model", warmup_requests=0, timeout=15,
                              arrival_mode="rate", requests_per_second=2.5,
                              slo={"max_error_rate_pct": 0})
    config, slo = build_experiment_config(req)
    assert config.execution.warmup_requests == 0
    assert config.target.timeout == 15
    assert config.arrival.requests_per_second == 2.5
    assert slo.max_error_rate_pct == 0
    assert "/" not in config.experiment.name


def test_hosted_demo_rejects_custom_prompts_and_old_artifacts(client, monkeypatch, tmp_path):
    monkeypatch.setenv("INFERLOAD_DEMO_ONLY", "1")
    monkeypatch.chdir(tmp_path)
    historic = tmp_path / "results" / "experiment-old"
    historic.mkdir(parents=True)
    (historic / "summary.json").write_text("{}")
    req = {"base_url": "/mock/v1", "model": "mock-llama3-8b", "prompts": ["custom"]}
    assert not client.post("/api/validate", json=req).json()["valid"]
    assert client.get("/api/history/experiment-old").status_code == 404
    assert client.get("/api/experiments/experiment-old/artifacts/summary.json").status_code == 404
    assert client.get("/api/history").json() == []


def test_web_validate_unreachable_target(client, probe_transport, monkeypatch):
    """Connection failures change reachability, not configuration validity."""
    def unavailable(request):
        raise httpx.ConnectError("offline by design", request=request)
    monkeypatch.setattr(probe_transport, "handler", unavailable)
    response = client.post("/api/validate", json={
        "base_url": "http://fixture.invalid/v1", "model": "test"
    })
    assert response.status_code == 200
    assert response.json()["valid"] is True
    assert response.json()["endpoint_reachable"] is False
    assert "ConnectError" in response.json()["endpoint_detail"]
