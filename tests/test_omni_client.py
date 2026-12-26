"""Offline protocol, spend boundary and decoded-media tests. No credentials or live HTTP."""
import base64
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

from core import omni_client as omni


def response(data, status=200):
    raw = data if isinstance(data, bytes) else json.dumps(data).encode()
    return Mock(status=status, read=Mock(return_value=raw))


def completed(**fields):
    return {"status": "completed", "steps": [
        {"type": "model_output", "content": [{"type": "video", **fields}]}]}


class OmniTransportTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.refs = []
        for slot in ("background", "left", "right", "anchor"):
            path = self.root / (slot + ".png")
            path.write_bytes(b"\x89PNG\r\n\x1a\n" + slot.encode())
            self.refs.append(path)
        self.opts = dict(scene_id=3, prompt="Ready?", references=self.refs,
                         seconds=6, resolution="720p", model=omni.DEFAULT_MODEL,
                         output=self.root / "scene_3.mp4", before_submit=Mock())
        self.secret = "fake-credential"
        self.enterContext(patch.dict("os.environ", {"GEMINI_API_KEY": self.secret}))
        self.enterContext(patch.object(omni.time, "sleep"))
        self.https = self.enterContext(patch.object(omni.http.client, "HTTPSConnection"))
        self.conn = self.https.return_value
        self.guard = self.enterContext(patch.object(omni, "validate_clip"))

    def test_historical_rest_payload_order_poll_and_download(self):
        self.conn.getresponse.side_effect = [
            response({"status": "queued", "id": "abc_7"}),
            response({"status": "in_progress"}),
            response(completed(uri=f"https://{omni.HOST}/v1beta/files/demo-1?key=discard")),
            response({"state": "PROCESSING"}), response({"state": "ACTIVE"}),
            response(b"movie")]
        output = omni.generate_clip(**self.opts)
        self.assertEqual(output.read_bytes(), b"movie")
        self.guard.assert_called_once()
        self.opts["before_submit"].assert_called_once()
        calls = self.conn.request.call_args_list
        self.assertEqual([c.args[:2] for c in calls], [
            ("POST", "/v1beta/interactions"),
            ("GET", "/v1beta/interactions/abc_7"), ("GET", "/v1beta/interactions/abc_7"),
            ("GET", "/v1beta/files/demo-1"), ("GET", "/v1beta/files/demo-1"),
            ("GET", "/v1beta/files/demo-1:download?alt=media")])
        self.assertTrue(all(c.args[0] == "generativelanguage.googleapis.com"
                            for c in self.https.call_args_list))
        self.assertTrue(all(c.args[3]["x-goog-api-key"] == self.secret for c in calls))
        body = json.loads(calls[0].args[2])
        self.assertEqual(body["model"], "gemini-omni-1.2-flash")
        self.assertIs(body["store"], True)
        self.assertIs(body["background"], False)
        self.assertEqual(body["response_format"], {"type": "video", "aspect_ratio": "9:16",
                         "resolution": "720p", "duration": "6s", "delivery": "uri"})
        self.assertEqual(body["input"][-1], {"type": "text", "text": "Ready?"})
        self.assertEqual(body["input"][:-1], [
            {"type": "image", "mime_type": "image/png",
             "data": base64.b64encode(p.read_bytes()).decode()} for p in self.refs])

    def test_inline_fallback_and_1080p(self):
        self.conn.getresponse.return_value = response({"output_video": {"data": "YWJj"}})
        self.opts.update(resolution="1080p", seconds=3, references=self.refs[:2])
        self.assertEqual(omni.generate_clip(**self.opts).read_bytes(), b"abc")
        body = json.loads(self.conn.request.call_args.args[2])
        self.assertEqual(body["response_format"]["resolution"], "1080p")
        self.assertEqual(body["response_format"]["duration"], "3s")

    def test_disallowed_shape_before_submit(self):
        for change in (dict(seconds=16), dict(seconds=5.5), dict(resolution="4k"),
                       dict(references=self.refs[:1]), dict(max_retries_per_scene=2)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                omni.generate_clip(**{**self.opts, **change})
        self.opts["before_submit"].assert_not_called()
        self.conn.request.assert_not_called()

    def test_missing_key_or_denied_confirmation_never_connects(self):
        with patch.dict("os.environ", {"GEMINI_API_KEY": ""}):
            with self.assertRaisesRegex(omni.OmniError, "GEMINI_API_KEY"):
                omni.generate_clip(**self.opts)
        self.opts["before_submit"].assert_not_called()
        self.opts["before_submit"].return_value = False
        with self.assertRaisesRegex(omni.OmniError, "not approved"):
            omni.generate_clip(**self.opts)
        self.https.assert_not_called()

    def test_filtered_completion_reports_text_and_scene_with_no_replacement(self):
        self.conn.getresponse.return_value = response({"status": "completed", "steps": [
            {"type": "model_output", "content": [{"type": "text", "text": "Safety block"}]}]})
        with self.assertRaisesRegex(omni.OmniError, "Scene 3: .*Safety block.*result/content_review"):
            omni.generate_clip(**self.opts)
        self.conn.request.assert_called_once()
        self.guard.assert_not_called()

    def test_safety_and_auth_failures_redacted_never_retried(self):
        for code in (400, 403, 429, 500):
            self.conn.request.reset_mock()
            self.opts["prompt"] = "Ready? https://example.invalid/secret\n::add-mask::abc"
            msg = f"safety denied {self.secret} token=private https://example.invalid/x"
            self.conn.getresponse.return_value = response({"error": {"message": msg}}, code)
            with self.subTest(status=code), self.assertRaises(omni.OmniError) as caught:
                omni.generate_clip(**self.opts)
            message = str(caught.exception)
            self.assertIn(f"Scene 3: HTTP {code} safety denied", message)
            self.assertNotIn("Ready?", message)
            self.assertNotIn("Prompt:", message)
            for hidden in (self.secret, "private", "example.invalid", "\n", "::"):
                self.assertNotIn(hidden, message)
            self.conn.request.assert_called_once()
        self.guard.assert_not_called()

    def test_provider_refusal_invalid_uri_and_timeout_never_retried(self):
        for item in (response({"status": "filtered"}),
                     response(completed(filtered=True, data="YWJj")),
                     response({"status": "completed", "steps": []}),
                     response(completed(uri="https://other.invalid/files/abc")),
                     response(completed(uri="//other.invalid/files/abc")),
                     response(completed(uri="files/../../something")),
                     response(b"invalid JSON"), TimeoutError(self.secret)):
            self.conn.request.reset_mock()
            self.conn.getresponse.side_effect = [item]
            with self.subTest(item=item), self.assertRaises(omni.OmniError) as caught:
                omni.generate_clip(**self.opts)
            self.assertNotIn(self.secret, str(caught.exception))
            self.conn.request.assert_called_once()
        self.guard.assert_not_called()

    def test_file_errors_do_not_create_another_interaction(self):
        self.conn.getresponse.side_effect = [
            response(completed(uri="files/item")),
            response({"state": "ACTIVE"}),
            response({"error": {"message": "Rejected by provider"}}, 403)]
        with self.assertRaisesRegex(omni.OmniError, "Scene 3: HTTP 403 Rejected by provider"):
            omni.generate_clip(**self.opts)
        self.assertEqual([c.args[0] for c in self.conn.request.call_args_list],
                         ["POST", "GET", "GET"])
        self.guard.assert_not_called()

    def test_mute_guard_rechecks_linter_and_budget_then_replaces(self):
        self.conn.getresponse.side_effect = [response(completed(data="YWJj")),
                                             response(completed(data="ZGVm"))]
        self.guard.side_effect = [omni.InvalidClip("silent"), -19]
        self.assertEqual(omni.generate_clip(**self.opts).read_bytes(), b"def")
        self.assertEqual(self.opts["before_submit"].call_count, 2)
        self.assertEqual(self.conn.request.call_count, 2)

    def test_budget_refusal_before_second_attempt(self):
        self.conn.getresponse.return_value = response(completed(data="YWJj"))
        self.guard.side_effect = omni.InvalidClip("silent")
        self.opts["before_submit"].side_effect = [None, ValueError("budget cap")]
        with self.assertRaisesRegex(ValueError, "budget cap"):
            omni.generate_clip(**self.opts)
        self.conn.request.assert_called_once()
        self.assertFalse(self.opts["output"].exists())

    def test_retry_bound_preserves_previously_good_output(self):
        self.conn.getresponse.return_value = response(completed(data="YWJj"))
        self.guard.side_effect = omni.InvalidClip("silent")
        self.opts["output"].write_bytes(b"good")
        for retries in (0, 1):
            self.conn.request.reset_mock()
            with self.assertRaisesRegex(omni.InvalidClip, "Scene 3"):
                omni.generate_clip(**self.opts, max_retries_per_scene=retries)
            self.assertEqual(self.conn.request.call_count, 1 + retries)
            self.assertEqual(self.opts["output"].read_bytes(), b"good")


class DecodedMediaTest(unittest.TestCase):
    def test_existing_local_media_and_mute_corruption(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "fixture.mp4"
            # Only existing local audio and a still are used. No provider calls.
            subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-loop", "1", "-framerate", "10",
                            "-i", root / "backgrounds/village_bg.png",
                            "-i", root / "bgm/cartoon_comedy_1.mp3", "-t", "0.5",
                            "-vf", "scale=90:160", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                            "-c:a", "aac", path], check=True, timeout=30)
            self.assertGreater(omni.validate_clip(path), -80)
            mute = path.with_name("mute.mp4")
            subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-i", path, "-c:v", "copy",
                            "-af", "volume=0", mute], check=True, timeout=30)
            with self.assertRaisesRegex(omni.InvalidClip, "silent"):
                omni.validate_clip(mute)
            mute.write_bytes(b"malformed")
            with self.assertRaises(omni.InvalidClip):
                omni.validate_clip(mute)


if __name__ == "__main__":
    unittest.main()
