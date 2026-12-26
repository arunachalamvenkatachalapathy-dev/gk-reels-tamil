"""Tamil GK Drive-stock publisher.

Publishes the next positively-cleared video straight from the owner's private
Drive stock (his approved plan, 2026-10-31): read-only keyless service account,
one video per due IST slot, YouTube only until a Meta identity is verified.
Never touches the question bank. Fails loudly; reserves state before upload.
"""
import textwrap
import shutil
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import time
import unicodedata
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote_plus

ROOT = Path(__file__).resolve().parents[1]
IST = timezone(timedelta(hours=5, minutes=30))
ZIP_NAME = re.compile(r"^GK_TA_private_(p\d+-e\d+)\.zip$")
TAMIL_CHAR = re.compile(r"[஀-௿]")
DRIVE_SCOPE = ["https://www.googleapis.com/auth/drive.readonly"]

# On-screen link (owner rule 2026-12-26): the tagged Amazon URL is burned into
# the last seconds of the frame, because YouTube never makes a Shorts comment or
# description link clickable. Starts with the 26 Dec evening pair; earlier
# renders are left alone.
OVERLAY_FROM_DATE = "2026-12-26"
OVERLAY_FROM_SLOT_NAME = "afternoon"
OVERLAY_SECONDS = 4.0
OVERLAY_WRAP = 26
OVERLAY_FONTS = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
)


OVERLAY_SLOT_ORDER = {"morning": 0, "afternoon": 1}


def overlay_needed(slot_key):
    """True from the 26 Dec evening slot onward; the 26 Dec morning render is untouched."""
    date, _, slot_name = (slot_key or "").partition(":")
    if len(date) != 10 or date[4] != "-" or date[7] != "-":
        return False
    if date != OVERLAY_FROM_DATE:
        return date > OVERLAY_FROM_DATE
    return OVERLAY_SLOT_ORDER.get(slot_name, 9) >= OVERLAY_SLOT_ORDER[OVERLAY_FROM_SLOT_NAME]


def _ensure_ffmpeg():
    ffmpeg, ffprobe = shutil.which("ffmpeg"), shutil.which("ffprobe")
    if ffmpeg and ffprobe:
        return ffmpeg, ffprobe
    print("ffmpeg not on this runner; installing it")
    subprocess.run(["sudo", "apt-get", "update", "-qq"], check=False)
    subprocess.run(["sudo", "apt-get", "install", "-y", "-qq", "ffmpeg"], check=False)
    ffmpeg, ffprobe = shutil.which("ffmpeg"), shutil.which("ffprobe")
    if not (ffmpeg and ffprobe):
        raise RuntimeError("ffmpeg and ffprobe are unavailable; refusing to publish without the on-screen affiliate link")
    return ffmpeg, ffprobe


def frame_dimensions(video_path):
    """(width, height) read from the file itself, not from the manifest."""
    ffmpeg, ffprobe = _ensure_ffmpeg()
    out = subprocess.check_output([ffprobe, "-v", "error", "-select_streams", "v:0",
                                   "-show_entries", "stream=width,height",
                                   "-of", "csv=p=0", str(video_path)]).decode().strip()
    width, height = [int(x) for x in out.splitlines()[0].split(",")[:2]]
    return width, height


def require_reel_aspect(video_path):
    """Refuse anything that is not 9:16. A reel or Short that ships square is a defect."""
    width, height = frame_dimensions(video_path)
    if not width or not height:
        raise ValueError("Could not read the frame size of " + str(video_path))
    ratio = width / float(height)
    if abs(ratio - 9.0 / 16.0) > 0.01:
        raise ValueError("Refusing to publish: frame is %dx%d, aspect %.3f, not 9:16" % (width, height, ratio))
    print("FRAME_ASPECT ok %dx%d (9:16)" % (width, height))
    return width, height


def burn_affiliate_link(video_path, url, seconds=OVERLAY_SECONDS):
    """Burn the tagged link into the last seconds of the frame; returns the new path."""
    ffmpeg, ffprobe = _ensure_ffmpeg()
    video_path = Path(video_path)
    out = video_path.with_name(video_path.stem + "-affiliate.mp4")
    duration = float(subprocess.check_output([ffprobe, "-v", "error", "-show_entries", "format=duration",
                                              "-of", "default=nw=1:nk=1", str(video_path)]).decode().strip())
    start = max(0.0, duration - seconds)
    font = next((f for f in OVERLAY_FONTS if Path(f).is_file()), None)
    # One drawtext per line, each from a file with no newline at all: a newline in
    # the text file is what put a missing-glyph box on the first live renders.
    filters = []
    for index, line in enumerate(textwrap.wrap(url, OVERLAY_WRAP) or [url]):
        line_file = video_path.with_name("affiliate-overlay-%d.txt" % index)
        line_file.write_text(line)
        options = ([("fontfile=" + font)] if font else []) + [
            "textfile=" + str(line_file), "fontsize=40", "fontcolor=white",
            "box=1", "boxcolor=black@0.65", "boxborderw=14",
            "x=(w-text_w)/2", "y=%d" % (110 + index * 52),
            "enable='between(t,%.2f,%.2f)'" % (start, duration),
        ]
        filters.append("drawtext=" + ":".join(options))
    subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-i", str(video_path), "-vf", ",".join(filters),
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
                    "-c:a", "copy", "-movflags", "+faststart", str(out)], check=True)
    print("AFFILIATE_OVERLAY burned %.1fs-%0.1fs into %s" % (start, duration, out.name))
    return out


# Affiliate links (owner rule 2026-12-25): a tagged Amazon search for the
# video's topic goes in the first comment and in the description. beggy-21 is
# his Associates tracking ID; the disclosure line is required by Amazon.
AFFILIATE_TAG = "beggy-21"
AFFILIATE_CHANNEL_LABEL = 'GK Snippets Tamil'
AFFILIATE_DEFAULT_QUERY = 'tnpsc books'
AFFILIATE_DEFAULT_LABEL = 'TNPSC'
AFFILIATE_DESC_HEAD = 'இந்த தலைப்புக்கான புத்தகங்கள்'
AFFILIATE_DISCLOSURE = 'இது affiliate லிங்க், சிறு கமிஷன் எனக்கு கிடைக்கும்.'
AFFILIATE_ASSOCIATE_LINE = 'Amazon Associate ஆக, தகுதியான வாங்குதல்களில் நான் கமிஷன் பெறுகிறேன்.'
AFFILIATE_COMMENT = 'இன்றைய கேள்விக்கான புத்தகங்கள் ({label}):\n{url}\nஇது affiliate லிங்க், சிறு கமிஷன் எனக்கு கிடைக்கும்.\nShorts கமெண்டில் லிங்க் கிளிக் ஆகாது, காபி செய்து பிரவுசரில் திறக்கவும்.\nஇலவச guide-க்கு "gk snippets" கமெண்ட் செய்யுங்கள்.'
AFFILIATE_TOPICS = (
    (("article", "constitution", "parliament", "president", "fundamental right", "amendment", "lok sabha", "rajya sabha", "supreme court", "governor"), "indian polity books", "Indian Polity"),
    (("river", "mountain", "monsoon", "climate", "latitude", "ocean", "desert", "rainfall", "soil", "glacier"), "indian geography books", "Indian Geography"),
    (("dynasty", "battle", "empire", "mughal", "chola", "harappan", "vedic", "inscription", "freedom struggle", "revolt"), "indian history books", "Indian History"),
    (("gdp", "rbi", "inflation", "budget", "repo rate", "fiscal", "tax", "bank rate", "sebi"), "indian economy books", "Indian Economy"),
    (("vitamin", "enzyme", "blood", "atom", "acid", "photosynthesis", "cell", "disease", "hormone"), "general science books", "General Science"),
)


def affiliate_pick(text):
    """Search words for the video's topic: a narrower subject when the text names one."""
    low = (text or "").lower()
    for words, query, label in AFFILIATE_TOPICS:
        if any(w in low for w in words):
            return query, label
    return AFFILIATE_DEFAULT_QUERY, AFFILIATE_DEFAULT_LABEL


def affiliate_url(query):
    return "https://www.amazon.in/s?k=" + quote_plus(query) + "&tag=" + AFFILIATE_TAG


def affiliate_description(description, query, label):
    head = AFFILIATE_DESC_HEAD + " (" + label + "): " + affiliate_url(query)
    return (description or "").rstrip() + "\n\n" + head + "\n" + AFFILIATE_DISCLOSURE + "\n" + AFFILIATE_ASSOCIATE_LINE


def affiliate_query_for(manifest):
    """(query, label) for a manifest when the main path did not compute it."""
    return affiliate_pick(manifest.get("title", "") + " " + manifest.get("description", ""))


def affiliate_comment(label, query):
    return AFFILIATE_COMMENT.format(label=label, url=affiliate_url(query))


def post_affiliate_comment(youtube, video_id, text):
    """First comment on the new upload. Never silent: a refusal is recorded and named."""
    try:
        body = {"snippet": {"videoId": video_id, "topLevelComment": {"snippet": {"textOriginal": text}}}}
        res = youtube.commentThreads().insert(part="snippet", body=body).execute()
        cid = res.get("id")
        print("AFFILIATE_COMMENT posted video=%s comment=%s" % (video_id, cid))
        return {"status": "posted", "comment_id": cid, "text": text}
    except Exception as exc:
        msg = str(exc)
        low = msg.lower()
        scope = "youtube.force-ssl" if ("scope" in low or "insufficient" in low or "forbidden" in low or "403" in low) else "unknown"
        print("::warning title=Affiliate comment not posted::channel=%s video=%s missing_scope=%s reason=%s" % (AFFILIATE_CHANNEL_LABEL, video_id, scope, msg[:200]))
        return {"status": "not_posted", "missing_scope": scope, "error": msg[:300], "text": text}



BANK_PATH = ROOT / "data" / "questions_ta.json"
_QUESTION_INDEX = {}


def load(p):
    return json.loads(Path(p).read_text())


def save(p, x):
    Path(p).write_text(json.dumps(x, ensure_ascii=False, indent=2) + "\n")


def persist(state_dir, state, config, note):
    save(state_dir / config["state_file"], state)
    subprocess.run(["git", "-C", str(state_dir), "add", config["state_file"]],
                   check=True, stdout=subprocess.DEVNULL)
    dirty = subprocess.run(["git", "-C", str(state_dir), "diff", "--cached", "--quiet"]).returncode != 0
    if not dirty:
        return
    for args in (
        ("commit", "-m", note),
        ("push", "origin", "HEAD:" + config["state_branch"]),
    ):
        subprocess.run(["git", "-C", str(state_dir), *args], check=True, stdout=subprocess.DEVNULL)


def parse_stock_name(name):
    """Question id from a stock ZIP name, or None for pilots/records/foreign files."""
    m = ZIP_NAME.match(name)
    return m.group(1) if m else None


def select_slot(now, config, state):
    local = now.astimezone(IST)
    today = local.date().isoformat()
    for name, clock in config["slots"].items():
        h, m = map(int, clock.split(":"))
        opening = local.replace(hour=h, minute=m, second=0, microsecond=0)
        lag = (local - opening).total_seconds()
        key = f"{today}:{name}"
        if name == "afternoon" and today <= config.get("studio_evening_until", ""):
            continue  # owner-scheduled Studio uploads hold the evening slot until that date
        if 0 <= lag < config["window_minutes"] * 60 and state.get("slots", {}).get(key, {}).get("status") != "published":
            return {"key": key, "slot": name, "opens_at": opening.isoformat(), "drift_seconds": round(lag)}
    return None


def select_run_slot(now, config, state, mode):
    if mode in ("facebook-retry", "instagram-retry"):
        return None
    if mode == "scheduled":
        return select_slot(now, config, state)
    local = now.astimezone(IST)
    return {"key": f"manual:{local.date()}", "slot": "manual", "opens_at": now.isoformat(), "drift_seconds": 0}


def dispatch_mode(event, mode=None):
    if event != "workflow_dispatch":
        return "scheduled"
    mode = mode or "manual"
    if mode not in ("manual", "scheduled", "facebook-retry", "instagram-retry"):
        raise ValueError("Invalid dispatch mode")
    return mode


def _letter(ch):
    return ch.isalpha() or unicodedata.category(ch).startswith("M")


def space_numbers(text):
    """Put a space between a number and a letter glued to it, in either
    direction, so a Tamil or English line reads as separate words instead of
    one run-together token. Hashtags and links are left untouched so '#GK2026'
    and URLs keep working."""
    if not isinstance(text, str) or not text:
        return text

    def fix(match):
        token = match.group(0)
        if token.startswith("#") or "://" in token or token.startswith("www."):
            return token
        out = []
        for ch in token:
            if out and ((out[-1].isdigit() and _letter(ch)) or (_letter(out[-1]) and ch.isdigit())):
                out.append(" ")
            out.append(ch)
        return "".join(out)

    return re.sub(r"\S+", fix, text)


def question_en_index():
    """English question text per question id, from the repo's own bank."""
    if _QUESTION_INDEX:
        return _QUESTION_INDEX
    try:
        items = load(BANK_PATH)
    except Exception as exc:
        print("Title repair: bank unavailable:", exc)
        return _QUESTION_INDEX
    if isinstance(items, dict):
        items = items.get("questions") or []
    for item in items:
        qid = item.get("id")
        text = item.get("question_en") or ""
        if qid and text:
            _QUESTION_INDEX[qid] = text
    return _QUESTION_INDEX


def _single_line(text):
    return re.sub(r"\s+", " ", (text or "")).strip()


def _question_only(text):
    """Drop leading quoted verse lines and any line breaks."""
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    while lines and (lines[0].startswith(('"', "\u201c", "'")) or lines[0].count('"') % 2 == 1):
        lines.pop(0)
    return _single_line(" ".join(lines))


def _fit_words(text, limit):
    """Cut at a word boundary, preferring a comma or colon break, never mid-word."""
    text = _single_line(text)
    if len(text) <= limit:
        return text
    head = text[:limit]
    for mark in (", ", ": ", "; "):
        cut = head.rfind(mark)
        if cut >= limit // 2:
            return head[:cut].strip()
    kept = ""
    for word in text.split():
        if len(kept + " " + word) > limit:
            break
        kept = (kept + " " + word).strip()
    kept = re.sub(r"\s+(of|in|on|at|by|for|to|with|and|or|the|a|an|from|is|are|was|were|that|this|which|who)$",
                  "", kept, flags=re.IGNORECASE).strip()
    return kept


def clean_title(title, question_en=None, limit=100, force=False):
    """One line, question only, no verse, no cut word. Unchanged when already clean."""
    original = title or ""
    broken = force or (
        ("\n" in original)
        or ("\u2026" in original)
        or len(original) > limit
        or bool(re.match(r'^\s*["\u201c\']', original))
    )
    if not broken:
        return original
    base = _question_only(question_en) or _question_only(original)
    if not base:
        base = _single_line(original)
    base = re.sub(r"\s*#shorts\b", "", base, flags=re.IGNORECASE)
    base = re.sub(r"[\s\u2026]+$", "", base).strip()
    if not base:
        return original
    suffix = " #Shorts"
    if len(base) <= limit:
        return base if len(base) + len(suffix) > limit else base + suffix
    kept = _fit_words(base, limit - len(suffix))
    return kept + suffix if kept else original


def validate_title(title):
    if not title or len(title) > 100:
        raise ValueError("Invalid title length")
    if TAMIL_CHAR.search(title):
        raise ValueError("YouTube title must be English; Tamil script is not allowed")


def apply_title_overrides(manifest, overrides, qid=None):
    """Swap a stock manifest title for its owner-approved override (2026-11-03:
    46 Drive-stock titles over the 100-char YouTube limit got shorter approved
    replacements). Keyed by question id; a missing or unrelated id leaves the
    manifest untouched. The override still goes through validate_title below."""
    if not overrides:
        return manifest
    videos = manifest.get("videos") or []
    if len(videos) != 1:
        return manifest
    key = qid or videos[0].get("question_id")
    new_title = overrides.get(key)
    if not new_title:
        return manifest
    manifest = dict(manifest)
    manifest["videos"] = [dict(videos[0], title=new_title)]
    return manifest


def validate_manifest(manifest, channel_id, title_overrides=None, qid=None):
    manifest = apply_title_overrides(manifest, title_overrides, qid)
    if manifest.get("destination_channel_id") != channel_id:
        raise ValueError("Stock manifest targets a different channel")
    videos = manifest.get("videos") or []
    if len(videos) != 1:
        raise ValueError("Stock ZIP must carry exactly one video manifest")
    v = dict(videos[0])
    spaced_title = space_numbers(v.get("title", ""))
    if spaced_title and len(spaced_title) <= 100:
        v["title"] = spaced_title
    elif spaced_title:
        print(f"Title left as written: spacing it would pass the 100-character limit ({len(spaced_title)})")
    qid_for_title = (v.get("question_id") or qid or "").strip()
    overrides = title_overrides or {}
    owner_title = overrides.get(qid_for_title) or overrides.get(v.get("question_id") or "")
    if not owner_title:
        repaired = clean_title(v.get("title", ""), question_en_index().get(qid_for_title))
        if repaired != v.get("title"):
            print("Title repaired:", v.get("title"), "->", repaired)
            v["title"] = repaired
    v["description"] = space_numbers(v.get("description", ""))
    validate_title(v.get("title", ""))
    if len(v.get("description", "")) > 5000:
        raise ValueError("Description too long")
    if not (0 < float(v.get("duration", 0)) <= 35.0):
        raise ValueError("Stock video exceeds the 35 s format cap")
    if not v.get("file") or not v.get("sha256"):
        raise ValueError("Manifest missing file or sha256")
    return v


def drive_client():
    from google.oauth2 import service_account
    from googleapiclient.discovery import build

    raw = os.environ.get("GDRIVE_SA_KEY_JSON", "").strip()
    if not raw:
        raise RuntimeError("Missing repository secret: GDRIVE_SA_KEY_JSON")
    info = json.loads(raw)
    creds = service_account.Credentials.from_service_account_info(info, scopes=DRIVE_SCOPE)
    return build("drive", "v3", credentials=creds)


def list_stock(drive, folder_id):
    items, token = [], None
    while True:
        resp = (
            drive.files()
            .list(
                q=f"'{folder_id}' in parents and trashed = false and name contains 'GK_TA_private_'",
                fields="nextPageToken, files(id,name,md5Checksum,size)",
                pageSize=1000,
                pageToken=token,
                orderBy="name",
            )
            .execute()
        )
        items.extend(resp.get("files", []))
        token = resp.get("nextPageToken")
        if not token:
            return items


def download_zip(drive, file_id, dest):
    from googleapiclient.http import MediaIoBaseDownload

    request = drive.files().get_media(fileId=file_id)
    with open(dest, "wb") as fh:
        downloader = MediaIoBaseDownload(fh, request)
        done = False
        while not done:
            _, done = downloader.next_chunk()


RETRYABLE_STATUSES = {500, 502, 503, 504}


def execute_read_with_retry(request, attempts=4, base_delay=2.0, sleep=time.sleep):
    """Run a read-only Google API request, retrying transient 5xx errors with backoff.

    Only for idempotent reads (no uploads). Non-transient errors and the final
    failure still raise, so nothing fails silently.
    """
    for attempt in range(1, attempts + 1):
        try:
            return request.execute()
        except Exception as exc:  # googleapiclient HttpError exposes .resp.status
            status = getattr(getattr(exc, "resp", None), "status", None)
            if status not in RETRYABLE_STATUSES or attempt == attempts:
                raise
            delay = base_delay * (2 ** (attempt - 1))
            print(f"  Transient YouTube read error {status} (attempt {attempt}/{attempts}); retrying in {delay:.0f}s")
            sleep(delay)


def recent_titles(youtube, scan):
    """Titles of the channel's recent uploads, including private/scheduled ones (owner OAuth)."""
    channels = execute_read_with_retry(youtube.channels().list(part="contentDetails", mine=True)).get("items", [])
    if len(channels) != 1:
        raise RuntimeError("OAuth identity mismatch while reading uploads playlist")
    uploads = channels[0]["contentDetails"]["relatedPlaylists"]["uploads"]
    titles, token = set(), None
    while len(titles) < scan:
        resp = execute_read_with_retry(
            youtube.playlistItems().list(part="snippet", playlistId=uploads, maxResults=min(50, scan), pageToken=token)
        )
        for item in resp.get("items", []):
            titles.add(item["snippet"].get("title", ""))
        token = resp.get("nextPageToken")
        if not token or len(resp.get("items", [])) == 0:
            break
    return titles


def choose_candidates(stock, config, state):
    published = set(state.get("published_ids", []))
    published.update(
        x.get("question_id") for x in state.get("slots", {}).values() if x.get("status") in ("pending", "ambiguous", "published")
    )
    blocked = set(config.get("quarantined_ids", []))
    out = []
    for item in sorted(stock, key=lambda f: f["name"]):
        qid = parse_stock_name(item["name"])
        if qid and qid not in published and qid not in blocked:
            out.append((qid, item))
    return out




def ig_caption_for(manifest):
    title = manifest.get("title", "").strip()
    tags = manifest.get("tags") or []
    if isinstance(tags, str):
        tags = [t.strip() for t in tags.split(",") if t.strip()]
    hashtags = ["#" + re.sub(r"[^0-9A-Za-z]+", "", str(t)) for t in tags]
    hashtags = [h for h in hashtags if len(h) > 1][:15]
    return (title + "\n\n" + " ".join(hashtags)).strip()[:2100]

def retry_facebook_failures(sd, state, config, drive, work):
    """Re-attempt Facebook for slots whose YouTube receipt is confirmed but whose
    Facebook destination failed. Never picks a new video; re-fetches the exact
    reserved asset from Drive and re-verifies its hash before upload."""
    if not (config.get("facebook_enabled") or config.get("instagram_enabled")):
        return
    today = datetime.now(IST).date().isoformat()
    pending = []
    for k, s in sorted(state.get("slots", {}).items()):
        if s.get("status") != "published":
            continue
        errs = s.get("destination_errors", {})
        if "facebook" in errs or "instagram" in errs:
            pending.append((k, s))
        elif config.get("instagram_enabled") and today in k and "instagram" not in s.get("destinations", {}):
            errs["instagram"] = "backfill: instagram enabled after publish"
            pending.append((k, s))
    if not pending:
        return
    sys.path.insert(0, str(ROOT / "scripts"))
    import meta_publish
    meta_publish.preflight_facebook()
    stock = list_stock(drive, config["drive_folder_id"])
    by_qid = {}
    for item in stock:
        q = parse_stock_name(item["name"])
        if q:
            by_qid[q] = item
    for key, slot in pending[:2]:
        qid = slot.get("question_id")
        item = by_qid.get(qid)
        if not item:
            raise RuntimeError(f"Facebook retry for {key}: stock asset {qid} not found in Drive")
        zip_path = work / item["name"]
        download_zip(drive, item["id"], zip_path)
        with zipfile.ZipFile(zip_path) as zf:
            manifest = validate_manifest(json.loads(zf.read("manifest.json").decode("utf-8")), config["channel_id"], config.get("title_overrides"), qid)
            video_bytes = zf.read(manifest["file"])
        if hashlib.sha256(video_bytes).hexdigest() != manifest["sha256"]:
            raise ValueError(f"Stock video hash mismatch for {qid}")
        errors = slot.get("destination_errors", {})
        destinations = slot.setdefault("destinations", {})
        video_path = None
        if config.get("facebook_enabled") and "facebook" in errors:
            existing = meta_publish.find_recent_reel(manifest["title"], slot.get("published_at"))
            if existing:
                receipt = existing
                print(f"Facebook retry adopted existing reel for {qid}: {receipt['id']}")
            else:
                video_path = work / manifest["file"]
                video_path.write_bytes(video_bytes)
                receipt = meta_publish.publish_facebook_reel(str(video_path), manifest["title"], manifest["description"], lambda cp: None)
            destinations["facebook"] = receipt
            errors.pop("facebook", None)
            persist(sd, state, config, f"Record retried Tamil stock Facebook receipt for {qid}")
            print(f"Facebook retry published {qid}: {receipt if isinstance(receipt, str) else receipt.get('id')}")
        if config.get("instagram_enabled") and "instagram" in errors:
            existing = meta_publish.find_recent_ig_reel(manifest["title"], slot.get("published_at"))
            if existing:
                destinations["instagram"] = existing
                print(f"Instagram retry adopted existing reel for {qid}: {existing['id']}")
            else:
                if video_path is None:
                    video_path = work / manifest["file"]
                    video_path.write_bytes(video_bytes)
                    if overlay_needed(key):
                        video_path = burn_affiliate_link(video_path, affiliate_url(affiliate_query_for(manifest)[0]))
                public_url = meta_publish.host_on_github_release(
                    str(video_path), "ig-host-" + key.replace(":", "-") + "-" + qid, Path(video_path).name)
                meta_publish.public_video(public_url, hashlib.sha256(Path(video_path).read_bytes()).hexdigest())
                receipt = meta_publish.publish_reel(public_url, ig_caption_for(manifest), lambda cp: None)
                destinations["instagram"] = receipt
            errors.pop("instagram", None)
            persist(sd, state, config, f"Record retried Tamil stock Instagram receipt for {qid}")
            print(f"Instagram retry published {qid}: {destinations['instagram'].get('id')}")

def main():
    config = load(ROOT / "data/stock_config.json")
    sd = Path(os.environ["PUBLICATION_STATE_DIR"])
    state_path = sd / config["state_file"]
    state = load(state_path) if state_path.is_file() else {"slots": {}, "published_ids": [], "checks": [], "skipped_external": []}
    now = datetime.now(timezone.utc)
    mode = dispatch_mode(os.getenv("GITHUB_EVENT_NAME"), os.getenv("DISPATCH_MODE"))
    slot = select_run_slot(now, config, state, mode)
    state.setdefault("checks", []).append(
        {"at": now.isoformat(), "run_id": os.getenv("GITHUB_RUN_ID"), "event": os.getenv("GITHUB_EVENT_NAME"), "slot": slot, "mode": mode}
    )
    state["checks"] = state["checks"][-500:]
    if config.get("facebook_enabled") or config.get("instagram_enabled"):
        retry_drive = drive_client()
        retry_work = Path(os.environ.get("RUNNER_TEMP", "/tmp")) / "tamil-stock-retry"
        retry_work.mkdir(parents=True, exist_ok=True)
        retry_facebook_failures(sd, state, config, retry_drive, retry_work)
    if not slot:
        persist(sd, state, config, "Record Tamil stock slot check")
        print("No active IST slot")
        return
    previous = state.setdefault("slots", {}).get(slot["key"], {})
    if previous.get("status") in ("pending", "ambiguous"):
        persist(sd, state, config, "Record blocked pending Tamil stock publication")
        raise RuntimeError("Reconcile pending receipt before retry")
    fb_enabled = config.get("facebook_enabled", False)
    ig_enabled = config.get("instagram_enabled", False)
    if not ig_enabled:
        print("Instagram disabled: Tamil IG publishing needs a Page token with instagram_basic and instagram_content_publish (pending owner).")

    drive = drive_client()
    stock = list_stock(drive, config["drive_folder_id"])
    candidates = choose_candidates(stock, config, state)
    if not candidates:
        persist(sd, state, config, "Record Tamil stock slot with no eligible candidate")
        print("No eligible stock candidate")
        return

    sys.path.insert(0, str(ROOT / "scripts"))
    from upload_youtube import get_youtube_client, upload_short

    for name in ("YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN"):
        if not os.getenv(name):
            raise RuntimeError("Missing repository secret: " + name)
    os.environ["YT_CHANNEL_ID"] = config["channel_id"]
    youtube = get_youtube_client()
    known_titles = recent_titles(youtube, int(config.get("recent_upload_scan", 50)))

    work = Path(os.environ.get("RUNNER_TEMP", "/tmp")) / "tamil-stock"
    work.mkdir(parents=True, exist_ok=True)
    chosen = None
    for qid, item in candidates:
        zip_path = work / item["name"]
        download_zip(drive, item["id"], zip_path)
        try:
            with zipfile.ZipFile(zip_path) as zf:
                manifest = validate_manifest(json.loads(zf.read("manifest.json").decode("utf-8")), config["channel_id"], config.get("title_overrides"), qid)
                video_bytes = zf.read(manifest["file"])
            if hashlib.sha256(video_bytes).hexdigest() != manifest["sha256"]:
                raise ValueError(f"Stock video hash mismatch for {qid}")
        except (ValueError, KeyError, zipfile.BadZipFile, json.JSONDecodeError) as exc:
            rejected = state.setdefault("rejected", [])
            rejected.append({"question_id": qid, "file": item["name"], "error": str(exc)[:200], "at": now.isoformat()})
            state["rejected"] = rejected[-500:]
            print(f"Reject {qid} ({item['name']}): {exc}")
            continue
        title_key = re.sub(r"\s+", "", manifest["title"])
        if manifest["title"] in known_titles or title_key in {re.sub(r"\s+", "", t) for t in known_titles}:
            state.setdefault("skipped_external", []).append({"question_id": qid, "reason": "title already on channel", "at": now.isoformat()})
            print(f"Skip {qid}: its title is already uploaded on the channel (owner-scheduled copy).")
            continue
        chosen = (qid, manifest, video_bytes)
        break
    if not chosen:
        persist(sd, state, config, "Record Tamil stock slot with all candidates skipped")
        print("All candidates skipped")
        return

    qid, manifest, video_bytes = chosen
    affiliate_query_used, affiliate_label_used = affiliate_pick(manifest["title"] + " " + manifest["description"])
    manifest["description"] = affiliate_description(manifest["description"], affiliate_query_used, affiliate_label_used)
    video_path = work / manifest["file"]
    video_path.write_bytes(video_bytes)
    if overlay_needed(slot["key"]):
        video_path = burn_affiliate_link(video_path, affiliate_url(affiliate_query_used))
    frame_width, frame_height = require_reel_aspect(video_path)
    state["slots"][slot["key"]] = dict(slot, status="pending", frame="%dx%d" % (frame_width, frame_height), question_id=qid, sha256=manifest["sha256"], run_id=os.getenv("GITHUB_RUN_ID"))
    persist(sd, state, config, "Reserve exact Tamil stock asset before external upload")
    try:
        receipt = upload_short(str(video_path), manifest["title"], manifest["description"], manifest.get("tags"))
    except Exception:
        state["slots"][slot["key"]]["status"] = "ambiguous"
        persist(sd, state, config, "Hold uncertain Tamil stock upload for reconciliation")
        raise
    destinations = {"youtube": receipt}
    state["slots"][slot["key"]].update(status="published", youtube_id=receipt, destinations=destinations, published_at=datetime.now(timezone.utc).isoformat())
    state.setdefault("published_ids", []).append(qid)
    persist(sd, state, config, "Record confirmed Tamil stock YouTube receipt")

    state["slots"][slot["key"]]["affiliate_comment"] = post_affiliate_comment(youtube, receipt, affiliate_comment(affiliate_label_used, affiliate_query_used))
    persist(sd, state, config, "Record Tamil stock affiliate comment status")
    if fb_enabled:
        try:
            import meta_publish
            meta_publish.preflight_facebook()
            fb_receipt = meta_publish.publish_facebook_reel(str(video_path), manifest["title"], manifest["description"], lambda cp: None)
            destinations["facebook"] = fb_receipt
            state["slots"][slot["key"]]["destinations"] = destinations
            persist(sd, state, config, "Record confirmed Tamil stock Facebook receipt")
        except Exception as exc:
            state["slots"][slot["key"]].setdefault("destination_errors", {})["facebook"] = str(exc)[:200]
            persist(sd, state, config, "Record Tamil stock Facebook destination failure")
            raise
    if ig_enabled:
        try:
            import meta_publish as mp
            mp.preflight()
            public_url = mp.host_on_github_release(str(video_path), "ig-host-" + slot["key"].replace(":", "-") + "-" + qid, Path(video_path).name)
            mp.public_video(public_url, hashlib.sha256(Path(video_path).read_bytes()).hexdigest())
            ig_receipt = mp.publish_reel(public_url, ig_caption_for(manifest), lambda cp: None)
            destinations["instagram"] = ig_receipt
            state["slots"][slot["key"]]["destinations"] = destinations
            persist(sd, state, config, "Record confirmed Tamil stock Instagram receipt")
        except Exception as exc:
            state["slots"][slot["key"]].setdefault("destination_errors", {})["instagram"] = str(exc)[:200]
            persist(sd, state, config, "Record Tamil stock Instagram destination failure")
            raise
    print(json.dumps({"question_id": qid, "youtube_id": receipt, "destinations": {k: (v if isinstance(v, str) else v.get("id")) for k, v in destinations.items()}, "slot": slot["key"], "drift_seconds": slot["drift_seconds"]}))


if __name__ == "__main__":
    main()
