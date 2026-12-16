---
name: codex-model-audit
description: "Compare observable answer quality, latency, token use, and audio-input support across Codex accounts or gateways that claim the same model. Use for controlled same-model audits; do not infer hidden routing, policy enforcement, or subscription tier from these checks alone."
---

# Codex Model Audit

Use this skill to run a small controlled canary across accounts or gateway routes that report the same model name. The goal is to collect comparable evidence without wasting quota or turning a few samples into a claim about “shadow bans” or degraded routing.

## What the checks can establish

- **Audio smoke test:** whether one route accepts the supplied audio input and returns its known digit sequence.
- **Quality canary:** exact-match accuracy on eight self-contained code-reasoning, numeric, and instruction-following tasks.
- **Operational signals:** wall-clock latency, returned token usage, response model label, and request IDs.

These are observations about sampled requests. They cannot by themselves identify hidden model weights, account risk status, internal policy enforcement, or subscription tier. A high score does not prove a specific checkpoint, and a rejection does not prove a shadow ban.

## Run a comparison

1. **Make each route addressable.** For account comparisons, give each account a stable gateway key, group, or endpoint. If a shared pool rotates accounts, join results to private gateway logs by request ID and report “pooled route” when attribution is uncertain. Do not assign a request to an account from call order.
2. **Fix request conditions.** Use the same advertised model, reasoning effort, gateway region, and suite. The script defaults to `low`, sends no tools, sets `store: false`, and uses a fresh `prompt_cache_key` per request.
3. **Start small.** One audio request plus one quality round is a screening run. For a decision such as buying a larger plan, use at least three independent quality rounds per route. Keep every round in the report.
4. **Never retry deterministic 4xx responses automatically.** A stable “audio input is not supported” error is an observation, not a transient failure. Retry budget belongs to the person paying for the tokens.

Run one command per stable route:

```powershell
$env:CODEX_AUDIT_API_KEY = "your-gateway-key"
python scripts/audit.py list-cases

python scripts/audit.py run `
  --base-url "http://127.0.0.1:8080/v1" `
  --model "your-model-name" `
  --label "account-a" `
  --suite all `
  --rounds 3 `
  --output "runs/account-a"
```

Use `--suite audio` for the cheapest capability check and `--suite quality` for text checks only. The key is read from an environment variable and is never written to results. For an unauthenticated local mock, pass `--no-auth`. Do not extract or reuse OAuth cookies from Codex to make this script work.

Combine private per-route results:

```powershell
python scripts/audit.py report `
  "runs/account-a/results.json" `
  "runs/account-b/results.json" `
  --output "runs/comparison.md"
```

## Interpret the evidence

Read [references/methodology.md](references/methodology.md) before adapting the suite or making a strong claim from its output.

| Observation | Reasonable interpretation | Avoid claiming |
|---|---|---|
| Audio returns `8259` | This request was accepted and the model recovered the spoken digits. | That audio works in every context or account. |
| HTTP 400 says audio input is unsupported | This route rejected this audio request with an explicit capability error. | That the account is banned, flagged, or permanently limited. |
| HTTP 401/403/429/5xx or timeout | Inconclusive; inspect the error and routing logs. | That the model lacks audio or reasoning ability. |
| One route gets more cases right across repeated rounds | Better observed accuracy on this small suite. | General intelligence ranking or proof of a hidden model swap. |
| One route is faster or uses fewer tokens | An operational difference on these requests. | Higher or lower quality by itself. |
| Response says the requested model name | The label returned by the endpoint. | Proof of which checkpoint, region, or policy served it. |

Quality and latency are separate findings. Report score distribution, per-case failures, median latency, and median output tokens. One unusually good or fast round is not enough to recommend upgrading a plan.

## Privacy and publication

Generated `results.json` files contain the endpoint URL, raw model output, token usage, prompt-cache keys, and request IDs. Keep them private unless you have reviewed and redacted them. Gateway logs may contain account names, emails, and credentials.

When publishing a study, share aggregate scores and anonymized labels, plus any non-sensitive request IDs only if the logs are already public. Do not publish API keys, cookies, account names, private prompts, or private gateway exports.

The original exploratory run that motivated this skill is documented in [references/original-study.md](references/original-study.md). It is context for the design, not a calibration target or proof of provider-side downgrading.
