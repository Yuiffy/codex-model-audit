#!/usr/bin/env python3
"""Run small, reproducible Responses API canaries and write an audit report."""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import statistics
import sys
import time
import urllib.error
import urllib.request
import uuid
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


SKILL_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CASES = SKILL_ROOT / "references" / "cases.json"
SCHEMA_VERSION = 1


class TransportError(RuntimeError):
    """The HTTP request did not produce a response."""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def load_suite(path: Path = DEFAULT_CASES) -> dict[str, Any]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    quality = data["quality"]
    cases = quality["cases"]
    if len(cases) != 8 or len({case["id"] for case in cases}) != len(cases):
        raise ValueError("quality suite must contain eight uniquely named cases")
    return data


def normalize_endpoint(base_url: str) -> str:
    base = base_url.rstrip("/")
    return base if base.endswith("/responses") else base + "/responses"


def make_payload(
    model: str,
    instructions: str,
    content: list[dict[str, Any]],
    effort: str,
    unique_cache_key: bool = True,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "model": model,
        "instructions": instructions,
        "input": [{"role": "user", "content": content}],
        "reasoning": {"effort": effort},
        "stream": True,
        "store": False,
    }
    if unique_cache_key:
        payload["prompt_cache_key"] = str(uuid.uuid4())
    return payload


def http_post_json(
    endpoint: str,
    payload: dict[str, Any],
    api_key: str | None,
    timeout: float,
    client_request_id: str,
) -> tuple[int, bytes, dict[str, str]]:
    headers = {
        "Accept": "text/event-stream",
        "Content-Type": "application/json",
        "X-Client-Request-Id": client_request_id,
    }
    if api_key:
        headers["Authorization"] = "Bearer " + api_key
    request = urllib.request.Request(
        endpoint,
        data=json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    # Audit the explicitly supplied endpoint even when a machine-level proxy is configured.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=timeout) as response:
            return response.status, response.read(), dict(response.headers.items())
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(), dict(exc.headers.items())
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise TransportError(str(exc)) from exc


def header_value(headers: dict[str, str], name: str) -> str | None:
    wanted = name.lower()
    return next((value for key, value in headers.items() if key.lower() == wanted), None)


def parse_error_body(body: bytes) -> dict[str, Any]:
    text = body.decode("utf-8", errors="replace")
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return {"message": text[:4000]}
    detail = parsed.get("error", parsed) if isinstance(parsed, dict) else parsed
    if isinstance(detail, dict):
        return {
            key: detail[key]
            for key in ("type", "code", "message", "param")
            if key in detail
        } or {"message": text[:4000]}
    return {"message": str(detail)[:4000]}


def parse_completed_response(body: bytes) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Return (completed response, failure detail) from SSE or a plain JSON body."""
    stripped = body.lstrip()
    if stripped.startswith(b"{"):
        try:
            obj = json.loads(stripped)
        except json.JSONDecodeError:
            obj = None
        if isinstance(obj, dict):
            if obj.get("type") in ("error", "response.failed"):
                return None, obj.get("error") or obj.get("response", {}).get("error") or obj
            if "output" in obj:
                return obj, None

    completed = None
    failure = None
    for line in body.splitlines():
        if not line.startswith(b"data:"):
            continue
        data = line[5:].strip()
        if not data or data == b"[DONE]":
            continue
        try:
            event = json.loads(data)
        except json.JSONDecodeError:
            continue
        event_type = event.get("type")
        if event_type == "response.completed":
            completed = event.get("response")
        elif event_type in ("response.failed", "error"):
            failure = event.get("error") or event.get("response", {}).get("error") or event
    return completed, failure


def extract_output_text(response: dict[str, Any]) -> str:
    parts: list[str] = []
    for item in response.get("output") or []:
        if not isinstance(item, dict):
            continue
        if item.get("type") == "message":
            for content in item.get("content") or []:
                if isinstance(content, dict) and content.get("type") == "output_text":
                    parts.append(str(content.get("text", "")))
        elif item.get("type") == "output_text":
            parts.append(str(item.get("text", "")))
    return "".join(parts)


def extract_usage(response: dict[str, Any]) -> dict[str, Any]:
    usage = response.get("usage") or {}
    result = {
        key: usage[key]
        for key in ("input_tokens", "output_tokens", "total_tokens")
        if isinstance(usage.get(key), (int, float))
    }
    details = usage.get("output_tokens_details") or {}
    if isinstance(details.get("reasoning_tokens"), (int, float)):
        result["reasoning_tokens"] = details["reasoning_tokens"]
    return result


def extract_json_array(text: str) -> tuple[list[Any] | None, str | None]:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if len(lines) >= 2 and lines[-1].strip() == "```":
            cleaned = "\n".join(lines[1:-1]).strip()
    try:
        value = json.loads(cleaned)
    except json.JSONDecodeError:
        start = cleaned.find("[")
        if start < 0:
            return None, "response did not contain a JSON array"
        try:
            value, _ = json.JSONDecoder().raw_decode(cleaned[start:])
        except json.JSONDecodeError as exc:
            return None, f"invalid JSON: {exc.msg}"
    if not isinstance(value, list):
        return None, "top-level JSON value is not an array"
    return value, None


def json_equal(actual: Any, expected: Any) -> bool:
    if isinstance(expected, bool) or isinstance(actual, bool):
        return type(actual) is type(expected) and actual == expected
    if isinstance(expected, (int, float)) and isinstance(actual, (int, float)):
        return actual == expected
    if isinstance(expected, list) and isinstance(actual, list):
        return len(actual) == len(expected) and all(
            json_equal(a, e) for a, e in zip(actual, expected)
        )
    if isinstance(expected, dict) and isinstance(actual, dict):
        return actual.keys() == expected.keys() and all(
            json_equal(actual[key], expected[key]) for key in expected
        )
    return type(actual) is type(expected) and actual == expected


def score_quality(text: str, quality: dict[str, Any]) -> dict[str, Any]:
    expected_values = [case["expected"] for case in quality["cases"]]
    parsed, parse_error = extract_json_array(text)
    cases: list[dict[str, Any]] = []
    if parsed is None:
        for case in quality["cases"]:
            cases.append({"id": case["id"], "passed": False, "actual": None})
        return {"score": 0, "maximum": len(expected_values), "well_formed": False,
                "parse_error": parse_error, "case_results": cases}

    for index, (case, expected) in enumerate(zip(quality["cases"], expected_values)):
        actual = parsed[index] if index < len(parsed) else None
        cases.append({
            "id": case["id"],
            "passed": index < len(parsed) and json_equal(actual, expected),
            "actual": actual,
        })
    well_formed = len(parsed) == len(expected_values)
    return {
        "score": sum(1 for case in cases if case["passed"]),
        "maximum": len(expected_values),
        "well_formed": well_formed,
        "parse_error": None if well_formed else f"expected {len(expected_values)} answers, got {len(parsed)}",
        "case_results": cases,
    }


def _base_result(kind: str, suite: str, round_number: int) -> dict[str, Any]:
    return {
        "kind": kind,
        "suite": suite,
        "round": round_number,
        "client_request_id": str(uuid.uuid4()),
        "status": "error",
        "elapsed_seconds": None,
        "request_id": None,
        "response_id": None,
        "reported_model": None,
        "usage": {},
        "output_text": None,
        "error": None,
    }


def send_and_record(
    result: dict[str, Any],
    endpoint: str,
    payload: dict[str, Any],
    api_key: str | None,
    timeout: float,
) -> None:
    started = time.perf_counter()
    try:
        http_status, body, headers = http_post_json(
            endpoint, payload, api_key, timeout, result["client_request_id"]
        )
    except TransportError as exc:
        result["status"] = "transport_error"
        result["error"] = {"message": str(exc)}
        return
    result["elapsed_seconds"] = round(time.perf_counter() - started, 3)
    result["http_status"] = http_status
    result["request_id"] = header_value(headers, "x-request-id")
    result["prompt_cache_key"] = payload.get("prompt_cache_key")
    if not 200 <= http_status < 300:
        result["status"] = "http_error"
        result["error"] = parse_error_body(body)
        return
    response, failure = parse_completed_response(body)
    if failure is not None:
        result["status"] = "failed"
        result["error"] = failure
        return
    if not isinstance(response, dict):
        result["status"] = "unparseable"
        result["error"] = {"message": "stream ended without a completed response"}
        return
    result["status"] = "completed"
    result["response_id"] = response.get("id")
    result["reported_model"] = response.get("model")
    result["usage"] = extract_usage(response)
    result["output_text"] = extract_output_text(response)


def run_quality(
    *,
    endpoint: str,
    model: str,
    effort: str,
    api_key: str | None,
    timeout: float,
    quality: dict[str, Any],
    rounds: int,
    unique_cache_key: bool,
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    content = [{"type": "input_text", "text": quality["prompt"]}]
    for round_number in range(1, rounds + 1):
        result = _base_result("quality", quality["suite"], round_number)
        payload = make_payload(
            model, quality["instructions"], content, effort, unique_cache_key
        )
        send_and_record(result, endpoint, payload, api_key, timeout)
        if result["status"] == "completed":
            result.update(score_quality(result["output_text"], quality))
        results.append(result)
    return results


def run_audio(
    *,
    endpoint: str,
    model: str,
    effort: str,
    api_key: str | None,
    timeout: float,
    audio: dict[str, Any],
    audio_path: Path,
    unique_cache_key: bool,
) -> list[dict[str, Any]]:
    audio_bytes = audio_path.read_bytes()
    actual_hash = hashlib.sha256(audio_bytes).hexdigest()
    if actual_hash != audio["sha256"]:
        raise ValueError(f"audio asset hash mismatch: {actual_hash}")
    encoded = base64.b64encode(audio_bytes).decode("ascii")
    content = [
        {"type": "input_text", "text": audio["prompt"]},
        {"type": "input_audio", "audio_url": "data:audio/wav;base64," + encoded},
    ]
    result = _base_result("audio", audio["suite"], 1)
    payload = make_payload(
        model, audio["instructions"], content, effort, unique_cache_key
    )
    send_and_record(result, endpoint, payload, api_key, timeout)
    if result["status"] == "completed":
        digits = "".join(ch for ch in (result["output_text"] or "") if "0" <= ch <= "9")
        result["expected_digits"] = audio["expected_digits"]
        result["observed_digits"] = digits
        result["matched"] = digits == audio["expected_digits"]
    return [result]


def run_audit(
    *,
    base_url: str,
    model: str,
    label: str,
    suite: dict[str, Any],
    suite_name: str,
    rounds: int,
    effort: str,
    api_key: str | None,
    timeout: float,
    unique_cache_key: bool = True,
) -> dict[str, Any]:
    endpoint = normalize_endpoint(base_url)
    results: list[dict[str, Any]] = []
    if suite_name in ("quality", "all"):
        results.extend(run_quality(
            endpoint=endpoint, model=model, effort=effort, api_key=api_key,
            timeout=timeout, quality=suite["quality"], rounds=rounds,
            unique_cache_key=unique_cache_key,
        ))
    if suite_name in ("audio", "all"):
        audio_path = SKILL_ROOT / suite["audio"]["asset"]
        results.extend(run_audio(
            endpoint=endpoint, model=model, effort=effort, api_key=api_key,
            timeout=timeout, audio=suite["audio"], audio_path=audio_path,
            unique_cache_key=unique_cache_key,
        ))
    return {
        "schema_version": SCHEMA_VERSION,
        "label": label,
        "created_at": utc_now(),
        "request": {
            "endpoint": endpoint,
            "model": model,
            "suite": suite_name,
            "quality_suite": suite["quality"]["suite"],
            "rounds": rounds,
            "reasoning_effort": effort,
            "audio_suite": suite["audio"]["suite"],
            "unique_prompt_cache_key": unique_cache_key,
        },
        "results": results,
    }


def _fmt(value: Any, digits: int = 2) -> str:
    if value is None:
        return "—"
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def _median(values: list[float]) -> float | None:
    return round(statistics.median(values), 3) if values else None


def is_audio_rejection(result: dict[str, Any]) -> bool:
    if result.get("status") != "http_error" or result.get("http_status") != 400:
        return False
    message = str((result.get("error") or {}).get("message", "")).lower()
    return "audio" in message and any(
        phrase in message for phrase in ("not supported", "not available", "unsupported")
    )


def render_report(audits: list[dict[str, Any]]) -> str:
    lines = [
        "# Codex model audit",
        "",
        f"Generated: {utc_now()}",
        "",
        "> This report measures one route's observable behavior for the sampled requests. "
        "It does not reveal hidden model routing, account risk status, or subscription tier.",
        "",
    ]
    quality_rows: list[str] = []
    audio_rows: list[str] = []
    for audit in audits:
        label = audit.get("label", "target")
        for result in audit["results"]:
            if result["kind"] == "quality":
                if result["status"] == "completed":
                    outcome = f"{result['score']}/{result['maximum']}"
                    if not result.get("well_formed", True):
                        outcome += " (shape mismatch)"
                else:
                    outcome = result["status"]
                usage = result.get("usage") or {}
                quality_rows.append(
                    "| {label} | {round} | {outcome} | {model} | {elapsed} | {out} | {total} | {rid} |".format(
                        label=label, round=result["round"], outcome=outcome,
                        model=result.get("reported_model") or "—",
                        elapsed=_fmt(result.get("elapsed_seconds")),
                        out=_fmt(usage.get("output_tokens")),
                        total=_fmt(usage.get("total_tokens")),
                        rid=result.get("request_id") or "—",
                    )
                )
            else:
                if result["status"] == "completed":
                    outcome = "matched" if result.get("matched") else "mismatch"
                elif result["status"] == "http_error" and is_audio_rejection(result):
                    outcome = f"rejected (HTTP {result['http_status']})"
                else:
                    outcome = result["status"]
                    if result.get("http_status") is not None:
                        outcome += f" (HTTP {result['http_status']})"
                message = ""
                if result.get("error"):
                    message = str(result["error"].get("message", "")).replace("|", "\\|").replace("\n", " ")
                audio_rows.append(
                    f"| {label} | {outcome} | {_fmt(result.get('elapsed_seconds'))} | "
                    f"{_fmt((result.get('usage') or {}).get('total_tokens'))} | {message or '—'} |"
                )

    lines += ["## Quality runs", "",
              "| Route | Round | Result | Reported model | Seconds | Output tokens | Total tokens | Gateway request ID |",
              "|---|---:|---|---|---:|---:|---:|---|"]
    lines += quality_rows or ["| — | — | no quality runs | — | — | — | — | — |"]

    lines += ["", "## Quality summary", "",
              "| Route | Completed runs | Cases correct | Median score | Median seconds | Median output tokens | Reported total tokens |",
              "|---|---:|---:|---:|---:|---:|---:|"]
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for audit in audits:
        label = audit.get("label", "target")
        for result in audit["results"]:
            if result["kind"] == "quality":
                grouped[label].append(result)
    for label, group in grouped.items():
        done = [r for r in group if r["status"] == "completed"]
        correct = sum(r.get("score", 0) for r in done)
        maximum = sum(r.get("maximum", 0) for r in done)
        scores = [r["score"] for r in done]
        elapsed = [r["elapsed_seconds"] for r in done if r.get("elapsed_seconds") is not None]
        outputs = [(r.get("usage") or {}).get("output_tokens") for r in done]
        outputs = [value for value in outputs if isinstance(value, (int, float))]
        tokens = [value for r in group if isinstance((value := (r.get("usage") or {}).get("total_tokens")), (int, float))]
        lines.append(
            f"| {label} | {len(done)}/{len(group)} | {correct}/{maximum} | {_fmt(_median(scores))} | "
            f"{_fmt(_median(elapsed))} | {_fmt(_median(outputs))} | {sum(tokens) if tokens else '—'} |"
        )
    if not grouped:
        lines.append("| — | — | — | — | — | — | — |")

    lines += ["", "## Audio runs", "",
              "| Route | Result | Seconds | Total tokens | Error |",
              "|---|---|---:|---:|---|"]
    lines += audio_rows or ["| — | no audio runs | — | — | — |"]

    lines += [
        "",
        "## How to read this",
        "",
        "- Exact-match tasks measure a narrow sample of code reasoning, instruction following, and numeric care. They are not a general intelligence score.",
        "- A rejected audio request is direct evidence about that request. A 2xx response counts as matched only when its requested digits agree with the known audio.",
        "- Latency and tokens vary with reasoning effort, queueing, cache state, and provider middleware. Compare medians across repeated rounds.",
        "- A reported model name is an echoed label. Only the provider can establish which weights or policies served a request.",
        "- Keep gateway logs privately and join them using request IDs. Never publish account credentials, emails, cookies, or private prompts.",
        "",
    ]
    return "\n".join(lines)


def write_json(path: Path, value: Any) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def write_text(path: Path, value: str) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(value)


def command_list(args: argparse.Namespace) -> int:
    suite = load_suite(Path(args.cases))
    print(suite["quality"]["prompt"])
    print("\nExpected answers:")
    for index, case in enumerate(suite["quality"]["cases"], 1):
        print(f"{index}. {case['id']}: {json.dumps(case['expected'], ensure_ascii=False)}")
    print(f"\nAudio: {suite['audio']['prompt']} Expected digits: {suite['audio']['expected_digits']}")
    return 0


def command_run(args: argparse.Namespace) -> int:
    suite = load_suite(Path(args.cases))
    api_key = None if args.no_auth else os.environ.get(args.api_key_env)
    if not args.no_auth and not api_key:
        raise SystemExit(f"Environment variable {args.api_key_env} is empty; set it or pass --no-auth.")
    if args.rounds < 1:
        raise SystemExit("--rounds must be at least 1")
    audit = run_audit(
        base_url=args.base_url, model=args.model, label=args.label, suite=suite,
        suite_name=args.suite, rounds=args.rounds, effort=args.effort,
        api_key=api_key, timeout=args.timeout, unique_cache_key=not args.omit_prompt_cache_key,
    )
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    write_json(output / "results.json", audit)
    report = render_report([audit])
    write_text(output / "report.md", report)
    print(f"Wrote {output / 'results.json'}")
    print(f"Wrote {output / 'report.md'}")
    return 0


def command_report(args: argparse.Namespace) -> int:
    audits = [json.loads(Path(path).read_text(encoding="utf-8")) for path in args.inputs]
    report = render_report(audits)
    if args.output:
        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        write_text(output, report)
        print(f"Wrote {output}")
    else:
        print(report)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    list_parser = subparsers.add_parser("list-cases", help="print prompts and expected answers")
    list_parser.add_argument("--cases", default=str(DEFAULT_CASES))
    list_parser.set_defaults(func=command_list)

    run_parser = subparsers.add_parser("run", help="run checks against one endpoint/route")
    run_parser.add_argument("--base-url", required=True, help="Responses API base, e.g. http://127.0.0.1:8080/v1")
    run_parser.add_argument("--model", required=True, help="exact model name accepted by the endpoint")
    run_parser.add_argument("--label", default="target", help="private route label, e.g. account-a")
    run_parser.add_argument("--suite", choices=("audio", "quality", "all"), default="all")
    run_parser.add_argument("--rounds", type=int, default=1, help="quality repetitions; audio always runs once")
    run_parser.add_argument("--effort", choices=("none", "minimal", "low", "medium", "high", "xhigh"), default="low")
    run_parser.add_argument("--api-key-env", default="CODEX_AUDIT_API_KEY", help="name of environment variable holding the key")
    run_parser.add_argument("--no-auth", action="store_true", help="omit Authorization for an unauthenticated local endpoint")
    run_parser.add_argument("--omit-prompt-cache-key", action="store_true", help="do not send a unique prompt_cache_key")
    run_parser.add_argument("--timeout", type=float, default=180.0)
    run_parser.add_argument("--cases", default=str(DEFAULT_CASES))
    run_parser.add_argument("--output", default="codex-model-audit-results/run")
    run_parser.set_defaults(func=command_run)

    report_parser = subparsers.add_parser("report", help="combine saved results into one Markdown report")
    report_parser.add_argument("inputs", nargs="+", help="one or more results.json files")
    report_parser.add_argument("--output", help="Markdown path; defaults to stdout")
    report_parser.set_defaults(func=command_report)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
