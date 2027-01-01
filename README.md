# InferLoad — LLM inference benchmarking and capacity analysis

Measure how an OpenAI-compatible model server responds as you change the number of requests, concurrency, prompts and output lengths. InferLoad records response timing, throughput and failures, then helps you compare **tested** configurations against your latency and error-rate objectives.

This is a single-host benchmark laboratory, not a chatbot, production load balancer, or predictor of unmeasured maximum capacity.

[Hosted demonstration](https://inferload.onrender.com/) · [Architecture](docs/architecture.md) · [Measurement methodology](docs/methodology.md)

## First browser benchmark: start here

InferLoad measures **client-observed** inference performance for an OpenAI-compatible
endpoint. It runs a sweep of concurrent workers, repeats trials, and compares
observed request throughput, error rate, time to first token (TTFT), and total
latency against service-level objectives (SLOs).

1. Install from a cloned repository with `python -m pip install -e .`.
2. Start `inferload web --host 127.0.0.1 --port 8000` and open
   http://127.0.0.1:8000.
3. Select **Load beginner demo**, then review the planned trial/request totals.
   The default configuration uses 1, 2, and 4 workers, 2 repetitions and 5
   measured requests per trial. Run without a model or API key.
4. Open Results after completion. A compliant concurrency is the highest
   **tested** point that meets the configured aggregate SLOs; it is not a
   guaranteed maximum or a prediction at higher load. TTFT requires streaming;
   missing measurements are not zeros. A tiny smoke run is not adequate for
   reliable tail-latency estimates. Inspect individual points and the report
   before making decisions.
5. For a real experiment, run locally against an endpoint you own or are
   authorized to load-test. Select the Ollama/vLLM preset or enter its base URL,
   configure a representative prompt set, and start small. An endpoint
   reachability check does not guarantee credential or model access.

**Safety and interpretation:** Hosted demo mode (`INFERLOAD_DEMO_ONLY=1`,
enabled for Render) accepts only the built-in mock endpoint, bounded trial
sizes, a fixed public sample prompt, and no external telemetry or API key. Hosted history only includes completed mock runs from the current server session, never earlier local or custom artifacts. Do not expose the unrestricted
local workbench on the public internet. Mock timings are synthetic and do
not indicate real GPU performance. GPU/KV-cache utilization is not inferred
from worker count. Original SLO evaluations are saved separately in
`capacity.json`; older results without that file show unknown compliance.
Credentials are excluded from newly generated result metadata. Never upload
old result artifacts or confidential prompts without reviewing them first.

## Choose your first experiment

| I want to… | Start here |
| --- | --- |
| Understand the interface without running a model | Browser console, **Demo Mock** preset. Results describe the built-in simulated server. |
| Measure a real inference service | Local console or CLI, using your own authorized OpenAI-compatible endpoint. |
| Find a tested configuration that meets a latency goal | Run a repeated concurrency sweep and the capacity analysis. |
| Investigate a regression | Compare two saved run files and inspect raw records and error breakdowns. |

## Install and run locally

Use Python 3.12+.

```sh
git clone https://github.com/Afnan-0206/inferLoad.git
cd inferLoad
python -m venv .venv
# Linux/macOS: source .venv/bin/activate
# Windows PowerShell: .\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
inferload web
```

Open [127.0.0.1:8000](http://127.0.0.1:8000). Use Demo Mock for a quick first run. Choose the target, workload levels, repetitions and SLOs; validate, run, then inspect Results and Report to understand the measured limits.

The local web console is intended for a trusted single-user environment. Do not expose a real operator console to untrusted users, use other people's endpoints without permission, or paste sensitive prompts/API keys into a public demonstration. The mock is useful to learn the workflow, not a GPU performance measurement.

## CLI examples

Choose and edit a configuration in [examples/](examples/) to match the local target and model. The following commands use the example configuration, which expects a compatible local endpoint:

```sh
inferload validate examples/basic.yaml
inferload run examples/basic.yaml
inferload experiment examples/concurrency_sweep.yaml
```

Read the actual output directory printed by the command. For a saved experiment directory:

```sh
inferload report PATH_TO_EXPERIMENT
inferload capacity PATH_TO_EXPERIMENT --slo examples/slo_local.yaml
inferload compare BASELINE_RUN.json CANDIDATE_RUN.json
```

If you do not have a target, run the repository's local mock integration benchmark:

```sh
python scripts/run_local_benchmark.py --config examples/integration.yaml
```

## What the data means

- **TTFT:** elapsed time until the first nonempty response chunk, when streaming timing is available.
- **Inter-chunk timing and total latency:** client-observed delay between chunks and until the response is complete.
- **Throughput, errors and percentiles:** request rate, server-reported tokens when provided, and the distribution of recorded observations.
- **Repeated experiments:** compare workload points and confidence estimates rather than interpreting a single measurement as capability.
- **Capacity report:** identifies the highest *observed compliant tested concurrency* for the supplied service-level objectives, not the server's absolute capacity.

Results are saved under the configured output directory as JSON/CSV, and experiment reports include Markdown and plots. History can reopen existing runs. See [results interpretation](docs/results-interpretation.md) and [experiments](docs/experiments.md).

## Implementation and tests

```text
YAML / browser form -> validated workload -> async runner
    -> inference HTTP client -> request records -> metrics and statistics
    -> experiment + SLO analysis -> reports / plots / artifacts
```

- [src/inferload/](src/inferload/): Python configuration, client, runner, metrics, telemetry and capacity analysis.
- [web console](src/inferload/web_static/): UI for the same backend and report artifacts.
- [tests/](tests/): unit and local integration checks.

```sh
python -m pip install -c requirements-test.txt -e '.[dev]'
python -m pytest -q
```

The CI matrix tests Python 3.12–3.14 using the same installation command. The integration tests start an isolated loopback OpenAI-compatible mock server; web reachability and telemetry failures are injected. No external provider or GPU is required. Mock results and demo metrics are synthetic, not real inference measurements.

For actual vLLM/GPU experiments, use [the real-server guide](docs/real_server.md), [GPU validation](docs/gpu-validation.md), [recorded GPU report](docs/results/vllm_gpu_validation.md), and [reproducibility checklist](docs/reproducibility.md). The repository contains documented examples and prior measurement reports; rerun on your own environment and report hardware, sampling controls, server settings and trial details.

## Limits and roadmap

- Supports OpenAI-compatible chat/completions. Streaming chunks may contain multiple model tokens; inter-chunk timing is not automatically exact per-token timing.
- Token throughput is reported when the server supplies usage metadata; missing counts should remain unavailable.
- Single-host results can reflect load-generator limits in addition to model-server behavior. The [distributed blueprint](docs/enterprise_scaling_architecture.md) is proposed architecture, not an implemented distributed runner or guaranteed concurrency envelope.
- Optional telemetry is observational: simultaneous changes do not establish causation.
- Do not extrapolate beyond tested configurations. Distributed load generation, richer arrival models and automated capacity recommendations remain future work.

License: [MIT](LICENSE).
