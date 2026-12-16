from __future__ import annotations

import importlib.util
import json
import threading
import unittest
from fractions import Fraction
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from itertools import combinations, permutations
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("codex_model_audit", ROOT / "scripts" / "audit.py")
audit = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(audit)


class MockResponsesHandler(BaseHTTPRequestHandler):
    requests: list[dict] = []

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        request = json.loads(self.rfile.read(length))
        self.__class__.requests.append(request)
        content = request["input"][0]["content"]
        if any(part["type"] == "input_audio" for part in content):
            output = "8259"
        else:
            suite = audit.load_suite()
            output = json.dumps([case["expected"] for case in suite["quality"]["cases"]])
        response = {
            "id": "resp_test",
            "model": request["model"],
            "output": [{"type": "message", "content": [{"type": "output_text", "text": output}]}],
            "usage": {"input_tokens": 100, "output_tokens": 10, "total_tokens": 110},
        }
        event = {"type": "response.completed", "response": response}
        body = ("data: " + json.dumps(event) + "\n\ndata: [DONE]\n\n").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("x-request-id", "req_test")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        pass


class AuditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.suite = audit.load_suite()

    def test_answer_keys_match_independent_calculations(self) -> None:
        a = [3, 1, 4, 1, 5, 9, 2]
        a[1:6:2] = a[5:0:-2]
        a[2:5] = a[-2:0:-2]

        functions = [lambda j, i=i: j + i + k for i in range(3) for k in range(i + 1)]
        closure_result = [fn(position) for position, fn in enumerate(functions)]

        permutation = next(
            "".join(candidate)
            for candidate in permutations("01234")
            if "".join(candidate[i] for i in (3, 0, 4, 1, 2)) == "24103"
        )

        iterator = iter(range(9))
        pairs = [[item, next(iterator, -1)] for item in iterator if item % 3 != 1]

        intervals = [
            (Fraction("0.13"), Fraction("1.51")),
            (Fraction("1.49"), Fraction("2.25")),
            (Fraction("2.29"), Fraction("2.51")),
        ]
        frames = sum(
            any(start <= Fraction(frame, 24) < end for start, end in intervals)
            for frame in range(100)
        )

        clips = [(0, 4, 8), (1, 2, 5), (2, 5, 7), (4, 7, 9), (5, 6, 4), (6, 9, 7), (7, 9, 5)]
        candidates = []
        for size in range(len(clips) + 1):
            for subset in combinations(range(len(clips)), size):
                if all(clips[left][1] <= clips[right][0] for left, right in zip(subset, subset[1:])):
                    candidates.append((sum(clips[i][2] for i in subset), "".join("ABCDEFG"[i] for i in subset)))
        best_clips = max(candidates)[1]

        letters = "".join(ch.lower() for ch in "bA-3aB9Z-z05C8ac" if ch.isalpha())
        last_occurrences = "".join(ch for i, ch in enumerate(letters) if ch not in letters[i + 1 :])
        transformed = "".join(ch.upper() if i % 2 == 0 else ch for i, ch in enumerate(last_occurrences))

        ordering = next(
            "".join(candidate)
            for candidate in permutations("ABCDEF")
            if candidate.index("D") == candidate.index("B") + 1
            and candidate.index("F") < candidate.index("C") < candidate.index("B")
            and candidate.index("E") == candidate.index("A") + 2
        )

        calculated = [a, closure_result, permutation, pairs, frames, best_clips, transformed, ordering]
        declared = [case["expected"] for case in self.suite["quality"]["cases"]]
        self.assertEqual(calculated, declared)

    def test_scoring_is_exact_and_requires_the_requested_shape(self) -> None:
        quality = self.suite["quality"]
        correct = [case["expected"] for case in quality["cases"]]
        scored = audit.score_quality(json.dumps(correct), quality)
        self.assertEqual(scored["score"], 8)
        self.assertTrue(scored["well_formed"])

        changed = [*correct]
        changed[7] = "AFCEBD"
        scored = audit.score_quality(json.dumps(changed), quality)
        self.assertEqual(scored["score"], 7)
        self.assertFalse(scored["case_results"][7]["passed"])

        short = audit.score_quality(json.dumps(correct[:-1]), quality)
        self.assertEqual(short["score"], 7)
        self.assertFalse(short["well_formed"])

    def test_fenced_json_is_accepted(self) -> None:
        text = "```json\n[3, 9, 1, 1, 9, 1, 2]\n```"
        value, error = audit.extract_json_array(text)
        self.assertEqual(value, [3, 9, 1, 1, 9, 1, 2])
        self.assertIsNone(error)

    def test_endpoint_normalization(self) -> None:
        self.assertEqual(audit.normalize_endpoint("http://127.0.0.1:8080/v1/"), "http://127.0.0.1:8080/v1/responses")
        self.assertEqual(audit.normalize_endpoint("https://example.test/v1/responses"), "https://example.test/v1/responses")

    def test_mock_responses_endpoint_end_to_end(self) -> None:
        MockResponsesHandler.requests = []
        server = ThreadingHTTPServer(("127.0.0.1", 0), MockResponsesHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            result = audit.run_audit(
                base_url=f"http://127.0.0.1:{server.server_port}/v1",
                model="example-model",
                label="mock",
                suite=self.suite,
                suite_name="all",
                rounds=1,
                effort="low",
                api_key=None,
                timeout=5,
            )
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

        self.assertEqual(len(MockResponsesHandler.requests), 2)
        for request in MockResponsesHandler.requests:
            self.assertEqual(request["model"], "example-model")
            self.assertEqual(request["reasoning"], {"effort": "low"})
            self.assertFalse(request["store"])
            self.assertTrue(request["stream"])
        self.assertNotEqual(
            MockResponsesHandler.requests[0]["prompt_cache_key"],
            MockResponsesHandler.requests[1]["prompt_cache_key"],
        )

        quality, audio = result["results"]
        self.assertEqual(quality["status"], "completed")
        self.assertEqual(quality["score"], 8)
        self.assertEqual(quality["request_id"], "req_test")
        self.assertEqual(quality["usage"]["total_tokens"], 110)
        self.assertEqual(audio["status"], "completed")
        self.assertTrue(audio["matched"])
        self.assertEqual(audio["observed_digits"], "8259")
        audio_part = MockResponsesHandler.requests[1]["input"][0]["content"][1]
        self.assertEqual(audio_part["type"], "input_audio")
        self.assertTrue(audio_part["audio_url"].startswith("data:audio/wav;base64,"))

        report = audit.render_report([result])
        self.assertIn("8/8", report)
        self.assertIn("| mock | matched |", report)

    def test_audio_rejection_is_reported_without_inventing_tokens(self) -> None:
        rejected = {
            "kind": "audio", "suite": "audio-digits-v1", "round": 1,
            "status": "http_error", "http_status": 400, "elapsed_seconds": 0.2,
            "error": {"code": "invalid_value", "message": "Audio input is not supported by this model."},
            "usage": {}, "output_text": None,
        }
        report = audit.render_report([{"label": "private-a", "results": [rejected]}])
        self.assertIn("rejected (HTTP 400)", report)
        self.assertIn("Audio input is not supported by this model.", report)
        self.assertIn("| private-a | rejected (HTTP 400) | 0.20 | — |", report)


if __name__ == "__main__":
    unittest.main()
