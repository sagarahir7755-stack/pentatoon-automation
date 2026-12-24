"""Four native-media posts using the unchanged v2.1 title and geometry checks."""
from __future__ import annotations

import os
from pathlib import Path
import re

import telegram_delivery_v21 as delivery
from core.studio_common import ff, require, save_json


def reviewed_titles(manifest):
    names = {k: name for s in manifest["scenes"] for k, name in s["public_names"].items()}
    m = {"cast": list(names), "reel": 22, "final_dimensions": [1080, 1920],
         "telegram_delivery": {"schema_version": 2, "editorial_review": True,
                               "public_names": names,
                               "titles": dict(zip(delivery.PLATFORMS, manifest["telegram_titles"]))}}
    return dict(zip(delivery.PLATFORMS, delivery.minimal_titles(m)))


def deliver(manifest, folder, run_id, cost, session=None):
    import requests
    folder = Path(folder)
    token, chat = os.getenv("TELEGRAM_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    require(token and chat and re.fullmatch("[1-9][0-9]*", run_id), "Missing Telegram setup or run ID")
    journal = folder / "telegram_delivery.json"
    require(not journal.exists(), "Delivery already attempted. Inspect the journal before resending.")
    titles = reviewed_titles(manifest)
    message = (f"Shorts — {titles['youtube']}\nReels — {titles['instagram']}\nFB — {titles['facebook']}\n"
               f"@pentatoon7 #PentaToon #pentatoon7 #HindiComedy\nresume_run_id = {run_id}\n"
               f"Estimated cost USD {cost:.2f}")
    if session is None:
        with requests.Session() as client:
            client.mount("https://", requests.adapters.HTTPAdapter(max_retries=0))
            return deliver(manifest, folder, run_id, cost, client)
    video = folder / "final.mp4"
    if video.stat().st_size > delivery.legacy.LIMIT:
        # Keep the CRF18 artifact intact. Bound only the Telegram stream at full dimensions.
        video = folder / "telegram_1080.mp4"
        ff("-i", folder / "final.mp4", "-c:v", "libx264", "-b:v", "8500k", "-maxrate", "9000k",
           "-bufsize", "9000k", "-c:a", "copy", "-movflags", "+faststart", video)
    media = [video, folder / "cover_frame.jpg", folder / "qa_contact_sheet.jpg"]
    require(all(p.is_file() and not p.is_symlink() and 0 < p.stat().st_size <= delivery.legacy.LIMIT
                for p in media), "Invalid Telegram media. See retained master artifacts.")
    entries = []
    for method, field, path in zip(("sendVideo", "sendDocument", "sendDocument", "sendMessage"),
                                   ("video", "document", "document", None), [*media, None]):
        row = {"method": method, "file": path.name if path else None, "status": "attempted"}
        entries.append(row)
        save_json(journal, entries)
        try:
            url = f"https://api.telegram.org/bot{token}/{method}"
            options = dict(timeout=(30, 300), allow_redirects=False)
            data = {"chat_id": chat}
            if path:
                if field == "video":
                    data["supports_streaming"] = "true"
                with path.open("rb") as stream:
                    response = session.post(url, files={field: (path.name, stream)}, data=data, **options)
            else:
                response = session.post(url, data=dict(data, text=message), **options)
            body = response.json()
            require(response.status_code == 200 and body["ok"] is True
                    and int(body["result"]["message_id"]) > 0, "Unconfirmed delivery")
            row.update(status="confirmed", message_id=body["result"]["message_id"])
            save_json(journal, entries)
        except Exception:
            raise RuntimeError(f"Telegram stopped at message {len(entries)}. Check the journal before retrying.") from None
    return entries
