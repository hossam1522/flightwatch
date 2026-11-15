from __future__ import annotations

import gzip
import io
import json
import unittest
import urllib.error
from unittest.mock import patch

from flightwatch import net


class FakeResponse:
    def __init__(self, body: bytes = b"{}", headers: dict[str, str] | None = None) -> None:
        self._body = body
        self.headers = headers or {}
        self.status = 200

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> FakeResponse:
        return self

    def __exit__(self, *exc_info: object) -> bool:
        return False


def http_error(code: int, body: bytes = b"nope") -> urllib.error.HTTPError:
    return urllib.error.HTTPError("https://example.test/x", code, "err", None, io.BytesIO(body))


class RequestTest(unittest.TestCase):
    def test_get_json_decodes_the_body(self) -> None:
        with patch("urllib.request.urlopen", return_value=FakeResponse(b'{"a": 1}')):
            self.assertEqual(net.get_json("https://example.test/x"), {"a": 1})

    def test_params_are_encoded(self) -> None:
        with patch("urllib.request.urlopen", return_value=FakeResponse()) as mocked:
            net.get_json(
                "https://example.test/x", params={"origin": "MAD", "limit": 5, "skip": None}
            )
        url = mocked.call_args.args[0].full_url
        self.assertIn("origin=MAD", url)
        self.assertIn("limit=5", url)
        self.assertNotIn("skip", url)

    def test_gzip_bodies_are_decompressed(self) -> None:
        body = gzip.compress(b'{"ok": true}')
        with patch(
            "urllib.request.urlopen", return_value=FakeResponse(body, {"Content-Encoding": "gzip"})
        ):
            self.assertEqual(net.get_json("https://example.test/x"), {"ok": True})

    def test_transient_errors_are_retried(self) -> None:
        responses = [http_error(503), http_error(429), FakeResponse(b'{"ok": true}')]
        with (
            patch("urllib.request.urlopen", side_effect=responses) as mocked,
            patch("time.sleep") as sleeper,
        ):
            self.assertEqual(net.get_json("https://example.test/x"), {"ok": True})
        self.assertEqual(mocked.call_count, 3)
        self.assertEqual(sleeper.call_count, 2)

    def test_client_errors_are_not_retried(self) -> None:
        with (
            patch("urllib.request.urlopen", side_effect=http_error(404, b"missing")) as mocked,
            patch("time.sleep"),
            self.assertRaises(net.HttpError) as ctx,
        ):
            net.get_json("https://example.test/x")
        self.assertEqual(mocked.call_count, 1)
        self.assertEqual(ctx.exception.status, 404)
        self.assertIn("missing", str(ctx.exception))

    def test_retries_are_bounded(self) -> None:
        with (
            patch("urllib.request.urlopen", side_effect=http_error(500)) as mocked,
            patch("time.sleep"),
            self.assertRaises(net.HttpError),
        ):
            net.get_json("https://example.test/x", attempts=2)
        self.assertEqual(mocked.call_count, 2)

    def test_url_errors_become_http_errors(self) -> None:
        with (
            patch("urllib.request.urlopen", side_effect=urllib.error.URLError("dns")),
            patch("time.sleep"),
            self.assertRaises(net.HttpError) as ctx,
        ):
            net.get_json("https://example.test/x", attempts=1)
        self.assertEqual(ctx.exception.status, 0)

    def test_invalid_json_is_reported(self) -> None:
        with (
            patch("urllib.request.urlopen", return_value=FakeResponse(b"<html>")),
            self.assertRaises(net.HttpError) as ctx,
        ):
            net.get_json("https://example.test/x")
        self.assertIn("invalid JSON", str(ctx.exception))

    def test_post_json_sends_a_body(self) -> None:
        with patch("urllib.request.urlopen", return_value=FakeResponse(b'{"ok": true}')) as mocked:
            net.post_json("https://example.test/hook", {"text": "hi"})
        request = mocked.call_args.args[0]
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(json.loads(request.data), {"text": "hi"})
        self.assertEqual(request.headers["Content-type"], "application/json")

    def test_post_text_sends_plain_text(self) -> None:
        with patch("urllib.request.urlopen", return_value=FakeResponse(b"ok")) as mocked:
            net.post_text("https://example.test/topic", "hello")
        request = mocked.call_args.args[0]
        self.assertEqual(request.data, b"hello")
        self.assertTrue(request.headers["Content-type"].startswith("text/plain"))

    def test_user_agent_is_not_a_python_default(self) -> None:
        with patch("urllib.request.urlopen", return_value=FakeResponse()) as mocked:
            net.get_json("https://example.test/x")
        headers = mocked.call_args.args[0].headers
        self.assertIn("flightwatch", headers["User-agent"])


if __name__ == "__main__":
    unittest.main()
