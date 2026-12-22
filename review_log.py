"""
Persistent sequential review log stored in private GitHub repo Clipmaster99/my-agent-logs.
"""

import base64
import json
import os
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

LOG_REPO = "Clipmaster99/my-agent-logs"
LOG_PATH = "review_log.json"
LOCAL_FALLBACK = os.path.join(os.path.dirname(__file__), "review_log.json")
IST = timezone(timedelta(hours=5, minutes=30))


def _github_headers(token: str) -> dict:
    return {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
        "User-Agent": "my-agent-moderation-log",
        "X-GitHub-Api-Version": "2022-11-28"
    }


def _fetch_github_log(token: str) -> tuple[list, str]:
    """Returns (entries_list, file_sha) from GitHub."""
    url = f"https://api.github.com/repos/{LOG_REPO}/contents/{LOG_PATH}"
    req = urllib.request.Request(url, headers=_github_headers(token), method="GET")
    with urllib.request.urlopen(req, timeout=15) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    sha = data.get("sha", "")
    raw_b64 = data.get("content", "")
    decoded = base64.b64decode(raw_b64).decode("utf-8") if raw_b64 else "[]"
    entries = json.loads(decoded)
    return (entries if isinstance(entries, list) else []), sha


def load_review_log(github_token: str = "") -> list:
    """Loads all sequential review entries."""
    if github_token:
        try:
            entries, _ = _fetch_github_log(github_token)
            return entries
        except Exception:
            pass
    if os.path.exists(LOCAL_FALLBACK):
        try:
            with open(LOCAL_FALLBACK, "r", encoding="utf-8") as f:
                data = json.load(f)
                return data if isinstance(data, list) else []
        except Exception:
            pass
    return []


def append_review_entry(
    title: str,
    story_link: str,
    ts_name: str,
    language: str = "Not provided",
    github_token: str = "",
    total_violations: int = None,
    rule_counts: dict = None,
    final_report: dict = None
) -> bool:
    """Appends one new reviewed story entry sequentially without disturbing the main app."""
    now_ist = datetime.now(IST).strftime("%d-%b-%Y %I:%M %p")
    clean_title = (title or "Untitled Story").strip()
    clean_link = (story_link or "").strip()
    clean_ts = (ts_name or "Not provided").strip()
    clean_lang = (language or "Not provided").strip()

    extra = {}
    if total_violations is not None:
        extra["total_violations"] = total_violations
    if rule_counts is not None:
        extra["rule_counts"] = rule_counts
    if final_report is not None:
        extra["final_report"] = final_report

    if github_token:
        try:
            entries, sha = _fetch_github_log(github_token)
            next_sr = (entries[-1]["sr_no"] + 1) if entries else 1
            entries.append({
                "sr_no": next_sr,
                "title": clean_title,
                "story_link": clean_link,
                "ts_name": clean_ts,
                "language": clean_lang,
                "review_date": now_ist,
                **extra
            })
            encoded_b64 = base64.b64encode(
                json.dumps(entries, ensure_ascii=False, indent=2).encode("utf-8")
            ).decode("ascii")
            payload = {
                "message": f"Log story #{next_sr}: {clean_title[:50]}",
                "content": encoded_b64,
                "sha": sha
            }
            url = f"https://api.github.com/repos/{LOG_REPO}/contents/{LOG_PATH}"
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode("utf-8"),
                headers={**_github_headers(github_token), "Content-Type": "application/json"},
                method="PUT"
            )
            with urllib.request.urlopen(req, timeout=15):
                return True
        except Exception:
            return False

    # Local fallback if no GitHub token is configured
    try:
        entries = load_review_log("")
        next_sr = (entries[-1]["sr_no"] + 1) if entries else 1
        entries.append({
            "sr_no": next_sr,
            "title": clean_title,
            "story_link": clean_link,
            "ts_name": clean_ts,
            "language": clean_lang,
            "review_date": now_ist,
            **extra
        })
        with open(LOCAL_FALLBACK, "w", encoding="utf-8") as f:
            json.dump(entries, f, ensure_ascii=False, indent=2)
        return True
    except Exception:
        return False
