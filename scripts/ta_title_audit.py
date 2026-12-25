"""One-off: audit live Tamil titles and repair the ones a verse or a cut broke.

Reads the published state branch, asks YouTube for every published video's
current title, and rewrites the broken ones with the same cleaning rule the
publish path now uses. Clean titles are left exactly as they are.
"""
import json
import os
import re
import sys
import time

from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import stock_publish as sp  # noqa: E402

PAUSE = float(os.environ.get("AUDIT_PAUSE", "1.2"))
REPORT = os.environ.get("AUDIT_REPORT", "ta_title_audit.json")


def youtube_client():
    creds = Credentials(
        token=None,
        refresh_token=os.environ["YT_REFRESH_TOKEN"].strip().strip('"\''),
        client_id=os.environ["YT_CLIENT_ID"].strip().strip('"\''),
        client_secret=os.environ["YT_CLIENT_SECRET"].strip().strip('"\''),
        token_uri="https://oauth2.googleapis.com/token",
    )
    return build("youtube", "v3", credentials=creds)


OVERRIDES = {
    # Hand-written where the question itself runs past the 100-character limit.
    "p0775-e3": "Who discovered the Pallavaram stone tool in 1863? #Shorts",
    "p1077-e2": "Which city is the Birbal Sahni Institute of Palaeosciences in? #Shorts",
    "p1324-e1": "Which Article makes free education a right for children aged 6 to 14? #Shorts",
    "p1429-e2": "Which constitution did India borrow Fundamental Rights from? #Shorts",
}


def is_broken(title, question_en=None):
    """A title needs repair when it carries a verse, a line break, an ellipsis, or is
    a shortened run of the question (the cut case)."""
    text = title or ""
    if ("\n" in text) or ("\u2026" in text) or text.strip().startswith(('"', "\u201c")):
        return True
    if not question_en:
        return False
    core = re.sub(r"\s*#shorts\s*$", "", text, flags=re.IGNORECASE).strip()
    question = re.sub(r"\s+", " ", sp._question_only(question_en)).strip()
    return bool(core) and question.startswith(core) and len(core) < len(question)


def main():
    with open(sys.argv[1], encoding="utf-8") as handle:
        state = json.load(handle)

    videos = {}
    for key, slot in (state.get("slots") or {}).items():
        vid = slot.get("youtube_id")
        if vid and slot.get("status") == "published":
            videos[vid] = {"slot": key, "question_id": slot.get("question_id")}

    bank = {}
    bank_error = ""
    try:
        bank_file = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "questions_ta.json")
        with open(bank_file, encoding="utf-8") as handle:
            items = json.load(handle)
        if isinstance(items, dict):
            items = items.get("questions") or []
        for item in items:
            qid = item.get("id")
            text = item.get("question_en") or ""
            if qid and text:
                bank[qid] = text
    except Exception as exc:
        bank_error = repr(exc)[:300]
    youtube = youtube_client()
    ids = list(videos)
    report = {"published": len(ids), "readable": 0, "bank_index": len(bank), "bank_error": bank_error, "broken": [], "fixed": 0, "errors": [], "changes": []}

    snippets = {}
    for start in range(0, len(ids), 50):
        batch = ids[start:start + 50]
        try:
            resp = youtube.videos().list(part="snippet", id=",".join(batch), maxResults=50).execute()
        except HttpError as exc:
            report["errors"].append({"stage": "list", "error": str(exc)[:300]})
            break
        for item in resp.get("items", []):
            snippets[item["id"]] = item["snippet"]
    report["readable"] = len(snippets)

    for vid, snip in snippets.items():
        title = snip.get("title", "")
        qid = videos[vid].get("question_id") or ""
        question_en = bank.get(qid)
        if qid in OVERRIDES:
            fixed = OVERRIDES[qid]
        elif is_broken(title, question_en):
            fixed = sp.clean_title(title, question_en, force=True)
        else:
            continue
        if fixed == title:
            continue
        entry = {"video_id": vid, "question_id": qid, "old": title, "new": fixed}
        report["broken"].append(entry)
        if fixed == title:
            continue
        body = {"title": fixed, "description": snip.get("description", ""), "categoryId": snip.get("categoryId") or "27"}
        if snip.get("tags"):
            body["tags"] = snip["tags"]
        if snip.get("defaultLanguage"):
            body["defaultLanguage"] = snip["defaultLanguage"]
        if snip.get("defaultAudioLanguage"):
            body["defaultAudioLanguage"] = snip["defaultAudioLanguage"]
        try:
            youtube.videos().update(part="snippet", body={"id": vid, "snippet": body}).execute()
        except HttpError as exc:
            report["errors"].append({"video_id": vid, "error": str(exc)[:300]})
            if "quota" in str(exc).lower():
                break
            continue
        report["fixed"] += 1
        report["changes"].append(entry)
        print("fixed", vid, "->", fixed)
        time.sleep(PAUSE)

    with open(REPORT, "w", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=1)
    print(json.dumps({k: v for k, v in report.items() if not isinstance(v, list)}))
    print("broken:", len(report["broken"]), "errors:", len(report["errors"]))


if __name__ == "__main__":
    main()
