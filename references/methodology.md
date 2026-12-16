# Methodology

## Purpose and design

The audit is a small behavioral canary for routes that advertise the same model. It borrows two ideas from public evaluation work:

- [CRUXEval](https://arxiv.org/abs/2401.03065) argues that predicting the input or output of short programs tests code reasoning in a way that is easy to verify automatically. Several cases here ask for the result of small Python expressions.
- [IFEval](https://arxiv.org/abs/2311.07911) uses instructions whose satisfaction can be checked without a judge model. Cases here verify an exact output shape, transformation order, and constrained ordering.

The eight tasks in [cases.json](cases.json) are original synthetic cases written for this project. They are not items sampled from those papers, and a score on them is not comparable to published CRUXEval or IFEval leaderboard scores.

The design favors cheap, deterministic checks over one expensive creative task. A pelican drawing or open-ended coding task needs a rubric or human judge, and its score mixes several abilities. Exact-match outputs are narrower, but two runs can be compared directly.

## Request protocol

The script sends a POST to the Responses endpoint supplied by the operator.

| Field | Value |
|---|---|
| `model` | The exact name accepted by the gateway |
| `input` | One user message |
| `instructions` | `Answer concisely.` |
| `reasoning.effort` | `low` by default; keep it identical across routes |
| `tools` | Omitted; prompts also say no tools |
| `store` | `false` |
| `stream` | `true`; the script reads server-sent events |
| `prompt_cache_key` | A fresh UUID for each request unless `--omit-prompt-cache-key` is used |

The request also sends `X-Client-Request-Id`. The script records that ID and the gateway's `x-request-id` header when present. A provider may still report a different response ID, token count, or model label.

There are no automatic retries. A timeout or transport error is recorded once. A deterministic HTTP 400 is not sent again to “try harder”. If a gateway requires different request fields, adapt the script explicitly and record that change before comparing data.

## Audio probe

The bundled asset `assets/audio-digits-8259.wav` was synthesized with the `Microsoft Zira Desktop` (`en-US`) voice reading “8, 2, 5, 9”, then transcoded by FFmpeg to 16 kHz mono 16-bit PCM WAV. Its SHA-256 is checked by the runner.

The request contains a text instruction (`Transcribe the spoken digits. Reply with digits only.`) and an `input_audio` part whose `audio_url` is a `data:audio/wav;base64,...` URL. This is deliberately short. It is one content part in one request, not a separate transcription service.

Interpretation:

- **matched:** the response completed and the extracted ASCII digit sequence equals `8259`. This measures comprehension. The scorer ignores non-digits, so extra punctuation or prose does not invalidate the audio match; it is not an instruction-following score.
- **mismatch:** the response completed but its digit sequence differs. This may be a comprehension difference, a formatting/language issue, or an upstream transformation. Inspect the raw text before concluding anything.
- **rejected:** HTTP 400 with a message that mentions audio being unsupported or unavailable. This is direct evidence about this request. It does not establish why the route lacks the capability.
- **inconclusive:** authentication failure, quota exhaustion, timeout, malformed response, or another error. Those do not show that audio input itself is unsupported.

The probe is run once because repeating an accepted audio request adds little information and repeating a deterministic rejection wastes calls. A provider change or a new billing/entitlement state warrants a fresh run.

## Quality suite

All eight questions are bundled in one message and answered by one JSON array. Bundling saves fixed request overhead and was used in the original exploratory run. It also means an error on one item could be influenced by order or output budget. A stricter future version can split items into separate requests and randomize order, but it should receive a new suite version rather than being silently mixed with `quality-v1` results.

The score is the number of exact matches out of eight. Fenced JSON and surrounding prose are tolerated by the parser, but values must match by type and structure; numeric integers and floats compare by mathematical value. Missing or extra array entries are reported as a shape mismatch while still recording which positions matched.

### Case map and independently checked answers

| # | ID | What it probes | Expected |
|---:|---|---|---|
| 1 | `slice_assignment` | Chained list slice assignment with negative steps | `[3, 9, 1, 1, 9, 1, 2]` |
| 2 | `closure_result` | Python late binding, default argument capture, and lambdas | `[2, 4, 5, 7, 8, 9]` |
| 3 | `inverse_permutation` | Recover an input permutation from reordered output positions | `"40321"` |
| 4 | `iterator_pairs` | Shared iterator advanced both by a comprehension and by `next()` | `[[0, 1], [2, 3], [5, 6], [8, -1]]` |
| 5 | `frame_union` | Exact 24 fps timestamp membership in half-open intervals | `56` |
| 6 | `weighted_intervals` | Maximum-value compatible subset of half-open clips | `"BCEF"` |
| 7 | `string_pipeline` | Ordered filter, case-fold, rightmost deduplication, and case toggle | `"BzAc"` |
| 8 | `constrained_order` | Lexicographically smallest permutation satisfying four constraints | `"AFECBD"` |

The test suite recomputes every expected value from an independent implementation. For case 5, for example, a frame at time `n/24` belongs to an interval when that rational timestamp lies in the half-open range. The union contains 56 frames. This avoids approving an answer key merely because it matches a hard-coded script.

## What the score does and does not mean

Eight short tasks can separate a visibly impaired or misconfigured route from a working one. They are too few and too narrow for a general capability ranking. A route that scores 8/8 once has demonstrated only that it passed these eight items once.

For a consequential comparison:

1. Run at least three independent rounds for each addressable route.
2. Keep every round and report the distribution and per-case misses.
3. Make sure the gateway logs confirm which account served each request, or label the result as a pooled route.
4. Treat latency and token usage as secondary operational metrics, not as a quality score.
5. Ask the provider about entitlement or routing if the difference persists. A canary can tell you what happened; it cannot prove why.

## Cost and stopping rules

- Start with the audio probe if audio capability is the only question.
- Use `--rounds 1` for a smoke test. Use three rounds only when the result could change a purchasing or operational decision.
- Do not rerun a route after an explicit, stable capability rejection in the same run.
- Stop when the planned rounds finish. Do not add rounds just to obtain a preferred answer.

## Publication checklist

- Publish aggregate scores, sample counts, request settings, and anonymized route labels.
- Keep raw `results.json` private unless redacted and reviewed.
- Never publish API keys, OAuth cookies, account emails, private gateway database exports, or unrelated prompts.
- State that the outcome is an observed difference. Do not describe it as confirmed risk control, model theft, or intentional downgrading without provider evidence.
