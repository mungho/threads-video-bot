"""Download public-domain / CC0 piano and calm tracks from Wikimedia Commons.

Uses the official Commons API and keeps only files whose license is Public
domain or CC0, so they may be redistributed in this public repo. Each file is
checked with ffprobe and recorded with its source page and license in
assets/backgrounds/audio/CREDITS.md.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

API = "https://commons.wikimedia.org/w/api.php"
UA = {"User-Agent": "threads-video-bot/1.0 (CC0 background music fetch; GitHub Actions)"}
OUT = Path("assets/backgrounds/audio")
# search query -> filename prefix the bot's music agent recognises
QUERIES = {
    "Chopin Nocturne": "piano_sad",
    "Satie Gymnopedie": "piano_sad",
    "Debussy Clair de lune": "lofi",
    "Schumann Traumerei": "lofi",
}
OK_LICENSE = re.compile(r"public domain|^pd\b|cc0", re.I)


def api(params: dict) -> dict:
    params = {**params, "format": "json", "formatversion": "2"}
    data: dict = {}
    for attempt in range(5):
        req = urllib.request.Request(API + "?" + urllib.parse.urlencode(params), headers=UA)
        with urllib.request.urlopen(req, timeout=60) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        code = (data.get("error") or {}).get("code", "")
        if "too-busy" not in code and code != "maxlag":
            return data
        print(f"  Commons search busy, retry in {30 * (attempt + 1)}s")
        time.sleep(30 * (attempt + 1))
    return data


def duration(path: Path) -> float:
    res = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(path)],
        capture_output=True, text=True,
    )
    try:
        return float(res.stdout.strip())
    except ValueError:
        return 0.0


def main() -> None:
    per_query = int(os.environ.get("PER_FOLDER", "2"))
    OUT.mkdir(parents=True, exist_ok=True)
    credits, seen = [], set()
    for query, prefix in QUERIES.items():
        data = api({
            "action": "query", "generator": "search", "gsrsearch": query, "gsrnamespace": 6,
            "gsrlimit": 30, "prop": "imageinfo", "iiprop": "url|extmetadata|mime",
        })
        pages = (data.get("query") or {}).get("pages") or []
        print(f"{query!r}: {len(pages)} results")
        if not pages:
            print("  api said:", json.dumps({k: v for k, v in data.items() if k != "query"})[:300])
        time.sleep(2)
        kept = 0
        for page in pages:
            if kept >= per_query:
                break
            title = page.get("title", "")
            info = (page.get("imageinfo") or [{}])[0]
            meta = info.get("extmetadata") or {}
            lic = (meta.get("LicenseShortName") or {}).get("value", "")
            mime = str(info.get("mime", ""))
            is_audio = mime.startswith("audio/") or (mime == "application/ogg" and not title.lower().endswith(".ogv"))
            if title in seen or not is_audio or not OK_LICENSE.search(lic):
                if len(seen) < 3:
                    print(f"  skip {title}: mime={mime} license={lic!r}")
                continue
            seen.add(title)
            slug = re.sub(r"[^a-z0-9]+", "_", Path(title.split(":", 1)[-1]).stem.lower()).strip("_")[:60]
            src = OUT / f"_tmp_{slug}{Path(info['url']).suffix}"
            dest = OUT / f"{prefix}_commons_{slug}.mp3"
            try:
                time.sleep(4)  # be polite to Wikimedia
                for attempt in range(3):
                    try:
                        req = urllib.request.Request(info["url"], headers=UA)
                        with urllib.request.urlopen(req, timeout=120) as resp:
                            src.write_bytes(resp.read())
                        break
                    except urllib.error.HTTPError as exc:
                        if exc.code != 429 or attempt == 2:
                            raise
                        wait = int(exc.headers.get("Retry-After") or 30)
                        print(f"  rate limited, waiting {wait}s")
                        time.sleep(min(wait, 120))
                subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(src), "-vn", "-ac", "2",
                                "-b:a", "160k", str(dest)], check=True)
            except Exception as exc:
                print(f"  skip {title}: {exc}")
                dest.unlink(missing_ok=True)
                continue
            finally:
                src.unlink(missing_ok=True)
            dur = duration(dest)
            if dur < 60 or dur > 900:
                print(f"  skip {title}: duration {dur:.0f}s")
                dest.unlink(missing_ok=True)
                continue
            kept += 1
            credits.append({"file": dest.name, "title": title, "license": lic,
                            "source": info.get("descriptionurl", ""), "duration_s": round(dur)})
            print(f"  ok {dest.name} ({dur:.0f}s, {lic})")
    if not credits:
        raise SystemExit("No tracks downloaded")
    lines = ["# Nhạc nền miễn phí bản quyền", "",
             "Tải từ Wikimedia Commons, chỉ giữ file có giấy phép Public domain hoặc CC0 (được dùng thương mại và phân phối lại).",
             "", "| File | Nguồn | Giấy phép | Thời lượng |", "|---|---|---|---|"]
    lines += [f"| {c['file']} | [{c['title']}]({c['source']}) | {c['license']} | {c['duration_s']}s |" for c in credits]
    (OUT / "CREDITS.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (OUT / "credits.json").write_text(json.dumps(credits, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
