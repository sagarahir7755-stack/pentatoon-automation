"""Minimal four-message text-only native Omni delivery; full quality remains on GitHub."""
from __future__ import annotations

import os
from pathlib import Path
import re

import telegram_delivery_v21 as delivery
from core.omni_safety_linter import lint_text
from core.studio_common import require, save_json

REPO = "sagarahir7755-stack/pentatoon-automation"
MASTER_ARTIFACT = "final-master-reel"


def _clean_title(value):
    require(isinstance(value, str), "Expected a reviewed platform title")
    first = value.splitlines()[0] if value.splitlines() else ""
    first = re.sub(r"(?<!\w)#[^\s#]+", "", first)
    first = re.sub(r"\s+", " ", first).strip()
    require(first and "#" not in first, "Missing clean one-line title")
    # The centralized identity denylist rejects cross-studio branding.
    lint_text(re.sub(r"(?i)@pentatoon7\b", "", first))
    require(all(handle.casefold() == "@pentatoon7"
                for handle in re.findall(r"@[A-Za-z0-9._]+", first)), "External handle forbidden")
    return first


def reviewed_titles(manifest):
    names = {k: name for s in manifest["scenes"] for k, name in s["public_names"].items()}
    titles = [_clean_title(title) for title in manifest["telegram_titles"]]
    m = {"cast": list(names), "reel": 22, "final_dimensions": [1080, 1920],
         "telegram_delivery": {"schema_version": 2, "editorial_review": True,
                               "public_names": names,
                               "titles": dict(zip(delivery.PLATFORMS, titles))}}
    return dict(zip(delivery.PLATFORMS, delivery.minimal_titles(m)))


def deliver(manifest, folder, run_id, cost, session=None):
    import requests
    folder = Path(folder)
    token, chat = os.getenv("TELEGRAM_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    require(token and chat and re.fullmatch(r"[1-9][0-9]*", run_id),
            "Missing Telegram setup or run ID")
    require(os.getenv("GITHUB_REPOSITORY", REPO) == REPO, "Unexpected repository")
    journal = folder / "telegram_delivery.json"
    require(not journal.exists(), "Delivery already attempted. Inspect journal before resending.")
    titles = reviewed_titles(manifest)
    messages = [
        titles["youtube"],
        titles["instagram"],
        titles["facebook"],
        f"https://github.com/{REPO}/actions/runs/{run_id}\nArtifact: {MASTER_ARTIFACT}",
    ]
    if session is None:
        with requests.Session() as client:
            client.mount("https://", requests.adapters.HTTPAdapter(max_retries=0))
            return deliver(manifest, folder, run_id, cost, client)
    entries = []
    for index, message in enumerate(messages, start=1):
        row = {"method": "sendMessage", "file": None, "status": "attempted"}
        entries.append(row)
        save_json(journal, entries)
        try:
            response = session.post(
                f"https://api.telegram.org/bot{token}/sendMessage",
                data={"chat_id": chat, "text": message, "disable_web_page_preview": "true"},
                timeout=(30, 300), allow_redirects=False,
            )
            body = response.json()
            require(response.status_code == 200 and body.get("ok") is True
                    and type(body["result"]["message_id"]) is int
                    and body["result"]["message_id"] > 0, "Unconfirmed delivery")
            row.update(status="confirmed", message_id=body["result"]["message_id"])
            save_json(journal, entries)
        except Exception:
            raise RuntimeError(f"Telegram stopped at message {index}. Check the journal before retrying.") from None
    return entries
