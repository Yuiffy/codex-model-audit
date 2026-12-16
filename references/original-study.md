# Original exploratory study

This repository grew out of a real comparison on 2026-12-16 (UTC+8). It explains why the suite looks the way it does. It is not a normative expected result and should not be cited as proof that an account was “shadow banned”.

## Setup

Three OAuth accounts behind one gateway advertised the same model name. The gateway's private usage/error logs were used to associate each returned gateway request ID with an account. Public labels here are anonymized:

| Public label | Requested model | Label returned by gateway | Reasoning effort |
|---|---|---|---|
| Route A | `gpt-6.3-astra` | `gpt-6.3-astra` | `low` |
| Route B | `gpt-6.3-astra` | `gpt-6.3-astra` | `low` |
| Route C | `gpt-6.3-astra` | `gpt-6.3-astra` | `low` |

Each quality request contained all eight cases in one message. No tools were provided. The requests used streaming Responses API calls and a fresh prompt-cache key. Assignment to routes in this exploratory run was uneven and partly opportunistic: later calls were inspected through private gateway logs before additional samples were collected.

## Quality observations

| Route | Round | Exact-match score | Failed case numbers | Output tokens | Gateway duration |
|---|---:|---:|---|---:|---:|
| A | 1 | 7/8 | 6 | 1203 | 57.259 s |
| A | 2 | 6/8 | 4, 8 | 1295 | 59.315 s |
| A | 3 | 6/8 | 4, 6 | 1318 | 62.485 s |
| B | 1 | 6/8 | 7, 8 | 1376 | 65.664 s |
| B | 2 | 6/8 | 4, 8 | 1293 | 57.169 s |
| C | 1 | 8/8 | none | 184 | 5.203 s |

On these samples, routes A and B made more misses and used more time and output tokens than route C. Route C also passed every case in its single round.

Those are observations, not a causal explanation. Route C had only one round, route A had three, and route B had two. The study was not blinded, all cases remain visible, and the gateway's echoed model label did not differ between routes. The total of `total_tokens` reported for these six requests was 9,303, but the primary comparison should separate correctness from resource use.

## Audio observations

During exploratory probing, routes A and B repeatedly returned HTTP 400 with `invalid_value` and a message equivalent to `Audio input is not supported by this model.` The gateway associated those failures with the same routes that later ran the text suite. Route C's operator separately reported a successful manual audio test; that manual response was not captured in the automated quality artifacts.

The audio result is evidence that these routes behaved differently on the tried requests. It does not establish the reason. Possibilities include a staged feature rollout, different account entitlements, different provider-side routing, or another configuration difference. Only the provider can identify which applies.

## Why the public skill is stricter

The exploratory run was useful for finding a lead. It was too small for a public recommendation such as “upgrade this account” or “these accounts are under risk control”. The reusable skill therefore adds:

- a fixed, versioned case file and independently checked answer key;
- one reproducible audio asset with a hash check;
- exact request settings and no automatic paid retries;
- per-round results, raw output capture, and request-ID recording;
- reporting for medians and every failed case instead of the best round;
- explicit limits on what the measurements can establish.

For a real decision, run the same planned number of rounds on each addressable route and keep all results.
