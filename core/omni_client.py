"""Gemini Interactions REST transport for the manual Omni workflow.

Protocol recovered from generate_reel_pro_engine.py and generate_test_reel.py
at 8c5c1e0. Reference order is supplied by the v2.2 compiler. Only an already
downloaded and demonstrably invalid clip may consume a second submission.
"""
from __future__ import annotations

import base64
import binascii
from contextlib import closing
import http.client
import json
import math
import os
from pathlib import Path
import re
import subprocess
import time
from urllib.parse import urlsplit

DEFAULT_MODEL = "gemini-omni-1.2-flash"
HOST = "generativelanguage.googleapis.com"
API = "/v1beta"
_PENDING = {"queued", "in_progress", "pending", "running"}


class OmniError(RuntimeError):
    """Terminal transport or provider error. Never retry a submission on this."""

    def __init__(self, message, *, phase="submit", status=None, category=None):
        super().__init__(message)
        self.phase = phase
        http = re.match(r"HTTP (\d{3})\b", message)
        self.status = status if status is not None else (int(http[1]) if http else None)
        if category:
            self.category = category
        elif self.status in (401, 403):
            self.category = "access_denied"
        elif self.status == 429:
            self.category = "rate_limit"
        elif self.status == 408:
            self.category = "unconfirmed"
        elif self.status and self.status >= 500:
            self.category = "provider_error"
        elif re.search(r"(?i)\b(?:prohibited content|filtered|safety block|content policy|"
                       r"content guidelines|blocked due to|refusal)\b", message):
            self.category = "content_review"
        elif self.status and 400 <= self.status < 500:
            self.category = "request_error"
        else:
            self.category = "unconfirmed"

    @property
    def definite_rejection(self):
        # A read error after submission says nothing about the original charge.
        if self.phase == "submit" and self.status is not None:
            return 400 <= self.status < 500 and self.status != 408
        return self.phase == "result" and self.category == "content_review"


class InvalidClip(RuntimeError):
    """A completed download that fails local video or native audio validation."""


def redact(text):
    """Keep diagnostics on one line and remove credentials and signed links."""
    text = str(text)
    for name in ("GEMINI_API_KEY", "TELEGRAM_TOKEN", "TELEGRAM_BOT_TOKEN",
                 "TELEGRAM_CHAT_ID", "GITHUB_TOKEN"):
        value = os.getenv(name, "").strip()
        if value:
            text = text.replace(value, "[REDACTED]")
    text = re.sub(r"(?i)(?:[a-z][\w+.-]*:)?//[^\s<>\"']+|www\.\S+", "[URL]", text)
    text = re.sub(r"(?i)\bbearer\s+[^\s\"',;]+", "[REDACTED]", text)
    text = re.sub(r"""(?ix)\b(?:[\w-]*token|[\w-]*api[_-]?key|authorization|key|secret)
                    ["']?\s*[:=]\s*["']?[^\s"',;}&]+""", "[REDACTED]", text)
    text = re.sub(r"AIza[\w-]{20,}|\d{5,}:[\w-]{20,}|[A-Za-z0-9_./+=-]{32,}",
                  "[REDACTED]", text)
    return " ".join(text.split()).replace("::", "∶∶")


def validate_clip(path):
    """Fully decode both tracks, requiring actual frames and audible RMS."""
    path = Path(path)
    if path.is_symlink() or not path.is_file():
        raise InvalidClip("Missing or unsafe clip")
    # Explicit maps fail closed on absent streams. Exclude attached cover art.
    args = ["ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-xerror",
            "-protocol_whitelist", "file,pipe", "-f", "mov", "-i", str(path),
            "-map", "0:V:0", "-map", "0:a:0",
            "-af", "astats=measure_perchannel=none:measure_overall=RMS_level",
            "-progress", "pipe:1", "-f", "null", "-"]
    try:
        result = subprocess.run(args, capture_output=True, timeout=120,
                                env={"PATH": os.getenv("PATH", os.defpath)})
    except (OSError, subprocess.TimeoutExpired):
        raise OmniError("Local FFmpeg validator unavailable or timed out", phase="local") from None
    frames = re.findall(rb"(?m)^frame=\s*(\d+)", result.stdout)
    if result.returncode or not frames or int(frames[-1]) < 2:
        raise InvalidClip("Corrupt media or missing video/audio stream")
    levels = re.findall(rb"RMS level dB:\s*([-+0-9.]+|[-+]?inf|nan)\s", result.stderr)
    rms = float(levels[-1]) if levels else -math.inf
    if not math.isfinite(rms) or rms <= -80:
        raise InvalidClip(f"Native audio missing or silent (RMS {rms:.2f} dBFS)")
    return rms


def payload(references, prompt, seconds, resolution, model):
    """Background, left, optional right, optional prior anchor, then text."""
    refs = tuple(Path(p) for p in references)
    if not (2 <= len(refs) <= 5 and len(set(refs)) == len(refs)):
        raise ValueError("Expected 2–5 distinct Omni references")
    if type(seconds) is not int or not 3 <= seconds <= 15 or resolution not in ("720p", "1080p"):
        raise ValueError("Unsupported Omni duration or resolution")
    if not re.fullmatch(r"gemini-omni-[a-zA-Z0-9.-]+", model) or not prompt.strip():
        raise ValueError("Missing prompt or invalid Omni model")
    parts = []
    for path in refs:
        if path.is_symlink() or not path.is_file():
            raise ValueError("Missing or unsafe Omni reference")
        data = path.read_bytes()
        if not data.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError("Original PNG references required")
        parts.append({"type": "image", "mime_type": "image/png",
                      "data": base64.b64encode(data).decode("ascii")})
    return {"model": model, "input": [*parts, {"type": "text", "text": prompt}],
            "store": True, "background": False,
            "response_format": {"type": "video", "duration": f"{seconds}s",
                                "aspect_ratio": "9:16", "resolution": resolution, "delivery": "uri"}}


def _reason(data):
    if not isinstance(data, dict):
        return "Unrecognized provider response"
    error = data.get("error") or data
    if isinstance(error, dict):
        fields = ("message", "reason", "block_reason", "blockReason", "failure_reason", "finish_reason", "finishReason",
                  "text", "status", "code", "type", "state")
        error = next((error[k] for k in fields if error.get(k)), None)
    return redact(error)[:400] if isinstance(error, (str, int)) else "Provider declined request"


def _request(key, path, *, body=None, media=False, timeout=60):
    phase = ("submit" if body is not None else "poll" if path.startswith("/interactions/")
             else "download" if media else "file_status")
    # Fixed destination, a single request per connection, no automatic retry or redirect.
    headers = {"x-goog-api-key": key, "Content-Type": "application/json"}
    try:
        with closing(http.client.HTTPSConnection(HOST, timeout=timeout)) as connection:
            connection.request("POST" if body is not None else "GET", API + path, body, headers)
            response = connection.getresponse()
            raw = response.read()
            status = response.status
    except (OSError, ValueError, http.client.HTTPException):
        raise OmniError("Google transport failed. Submission status unknown, stopping.", phase=phase) from None
    if not 200 <= status < 300:
        try:
            reason = _reason(json.loads(raw))
        except ValueError:
            reason = "Non-JSON response"
        raise OmniError(f"HTTP {status} {reason}", phase=phase, status=status)
    if media and not raw.lstrip().startswith((b"{", b"<", b"[")):
        return raw
    try:
        data = json.loads(raw)
    except ValueError:
        raise OmniError("Malformed Google response", phase=phase) from None
    if media or not isinstance(data, dict) or data.get("error"):
        raise OmniError(_reason(data), phase=phase)
    return data


def _guard_filtered(obj):
    if not isinstance(obj, dict):
        raise OmniError("Malformed provider result", phase="result")
    reasons = {"safety", "blocked", "filtered", "refusal", "prohibited_content", "blocklist"}
    if (obj.get("blocked") or obj.get("filtered") or obj.get("block_reason") or obj.get("blockReason")
            or any(str(obj.get(k, "")).lower() in reasons
                   for k in ("status", "type", "finish_reason", "finishReason"))):
        raise OmniError("Filtered output: " + _reason(obj), phase="result", category="content_review")
    if obj.get("type") == "error":
        raise OmniError(_reason(obj), phase="result")


def _video_part(data):
    _guard_filtered(data)
    for field in ("promptFeedback", "prompt_feedback"):
        if data.get(field):
            _guard_filtered(data[field])
    if data.get("status") not in (None, "completed"):
        raise OmniError(_reason(data), phase="result")
    reason = _reason(data)
    video = None
    for step in reversed(data.get("steps", [])):
        _guard_filtered(step)
        if step.get("type") == "model_output":
            for part in step.get("content", []):
                _guard_filtered(part)
                if part.get("type") == "video" and video is None:
                    video = part
                if part.get("type") == "text":
                    reason = _reason(part)
    if data.get("output_video"):
        _guard_filtered(data["output_video"])
    if video is not None:
        return video
    if data.get("output_video"):
        return data["output_video"]
    raise OmniError("Missing video: " + reason, phase="result")


def _download(key, body):
    data = _request(key, "/interactions", body=body, timeout=900)
    iid = data.get("id")
    deadline = time.monotonic() + 900
    while data.get("status") in _PENDING:
        _guard_filtered(data)
        if not iid or not re.fullmatch(r"[A-Za-z0-9_-]+={0,2}", iid):
            raise OmniError("Missing or malformed interaction ID", phase="poll")
        if time.monotonic() >= deadline:
            raise OmniError("Interaction polling timed out", phase="poll")
        time.sleep(10)
        data = _request(key, "/interactions/" + iid)

    part = _video_part(data)
    if part.get("data"):
        try:
            return base64.b64decode(part["data"], validate=True)
        except (binascii.Error, ValueError):
            raise OmniError("Malformed inline video response", phase="result") from None

    # Never forward headers to a returned URL. Extract only a permitted file ID.
    uri = urlsplit(part.get("uri", ""))
    match = re.fullmatch(r"/?(?:v1beta/)?files/([A-Za-z0-9_-]+)(?::download)?", uri.path)
    if not match or ((uri.scheme or uri.netloc) and (uri.scheme != "https" or uri.netloc != HOST)):
        raise OmniError("Missing or untrusted Google file URI", phase="result")
    path = "/files/" + match[1]
    deadline = time.monotonic() + 600
    while True:
        meta = _request(key, path)
        _guard_filtered(meta)
        if meta.get("state") == "ACTIVE":
            return _request(key, path + ":download?alt=media", media=True, timeout=300)
        if meta.get("state") != "PROCESSING" or time.monotonic() >= deadline:
            raise OmniError("File failed or timed out: " + _reason(meta), phase="file_status")
        time.sleep(5)


def generate_clip(*, scene_id, prompt, references, seconds, resolution, model,
                  output, before_submit, max_retries_per_scene=1):
    """Check the caller's linter and spend cap immediately before each POST."""
    if not str(scene_id).isdecimal():
        raise ValueError("Expected a numeric scene ID")
    if type(max_retries_per_scene) is not int or max_retries_per_scene not in (0, 1):
        raise ValueError("Omni permits at most one invalid-clip retry")
    key = os.getenv("GEMINI_API_KEY", "").strip()
    if not key:
        raise OmniError("GEMINI_API_KEY required for paid Omni generation")
    body = json.dumps(payload(references, prompt, seconds, resolution, model),
                      ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    for attempt in range(max_retries_per_scene + 1):
        if before_submit() is False:
            raise OmniError(f"Scene {scene_id}: submission not approved")
        try:
            video = _download(key, body)
        except OmniError as exc:
            reason = redact(exc)
            # The provider may echo a truncated prompt. Keep its instructions out of logs.
            prefix = redact(prompt)[:40]
            if prefix and prefix in reason:
                reason = reason.split(prefix, 1)[0] + "[prompt omitted]"
            reason = reason[:400]
            raise OmniError(f"Scene {scene_id}: {reason} [{exc.phase}/{exc.category}]",
                            phase=exc.phase, status=exc.status, category=exc.category) from None
        except (TypeError, ValueError, AttributeError, KeyError):
            raise OmniError(f"Scene {scene_id}: malformed response", phase="result") from None
        # Never replace a previous successful result with an unchecked download.
        candidate = output.with_suffix(f".attempt{attempt + 1}.part")
        candidate.write_bytes(video)
        try:
            validate_clip(candidate)
        except InvalidClip as exc:
            if attempt == max_retries_per_scene:
                raise InvalidClip(f"Scene {scene_id}: {exc}") from None
            print(f"WARN Scene {scene_id}: {exc}. Rechecking budget for one replacement.", flush=True)
        else:
            candidate.replace(output)
            return output
