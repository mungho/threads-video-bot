"""Download a few public-domain / CC0 calm background clips from Wikimedia Commons.

Each clip is center-cropped to 1080x1920, trimmed to <= 60 s, muted, and saved to
assets/backgrounds/video with its source and license in CREDITS.md.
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
UA = {"User-Agent": "threads-video-bot/1.0 (CC0 background video fetch; GitHub Actions)"}
OUT = Path("assets/backgrounds/video")
QUERIES = [q.strip() for q in os.environ.get("BG_QUERIES", "").split(",") if q.strip()] or [
    "street walking daytime", "city street sunny", "park walking", "flower field", "cherry blossom",
    "sea waves beach", "tropical beach", "waterfall", "forest sunlight", "meadow", "clouds blue sky timelapse",
    "river boat", "market street", "rice field", "garden flowers", "lake mountains"]
# A clip's title must mention one of these and none of the BAD words (skips old newsreels, disasters, people).
GOOD = re.compile(r"rain|drop|cloud|wave|sea|ocean|beach|forest|stream|river|snow|sunset|sky|leaves|lake|coffee|latte|tea|cook|pan|food|city|street|walk|park|market|blossom|flower|field|meadow|garden|waterfall|tropical|mountain|boat|rice|sun", re.I)
BAD = re.compile(r"\b1[89]\d\d\b|tornado|storm|flood|war\b|news|interview|speech|lecture|crash|wildfire|forest fire|burning|earhart|trailer|protest|police|military|night|dark|rain|storm|fog|smoke|accident|traffic jam", re.I)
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


def fetch(url: str, dest: Path) -> None:
    for attempt in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=180) as resp:
                dest.write_bytes(resp.read())
            return
        except urllib.error.HTTPError as exc:
            if exc.code != 429 or attempt == 2:
                raise
            time.sleep(min(int(exc.headers.get("Retry-After") or 30), 120))


def main() -> None:
    want = int(os.environ.get("BG_CLIPS", "4"))
    OUT.mkdir(parents=True, exist_ok=True)
    credits, seen = [], set()
    for query in QUERIES:
        if len(credits) >= want:
            break
        data = api({
            "action": "query", "generator": "search", "gsrsearch": f"{query} filetype:video",
            "gsrnamespace": 6, "gsrlimit": 20, "prop": "imageinfo", "iiprop": "url|extmetadata|mime|size|dimensions",
        })
        pages = (data.get("query") or {}).get("pages") or []
        print(f"{query!r}: {len(pages)} results")
        for page in pages:
            info = (page.get("imageinfo") or [{}])[0]
            lic = ((info.get("extmetadata") or {}).get("LicenseShortName") or {}).get("value", "")
            title = page.get("title", "")
            dur = float(info.get("duration") or 0)
            if title in seen or not OK_LICENSE.search(lic) or int(info.get("size") or 0) > 150_000_000:
                continue
            if not GOOD.search(title) or BAD.search(title):
                continue
            if dur and dur < 8:
                continue
            if int(info.get("height") or 0) < 700:
                continue
            seen.add(title)
            slug = re.sub(r"[^a-z0-9]+", "_", Path(title.split(":", 1)[-1]).stem.lower()).strip("_")[:50]
            raw = OUT / f"_raw_{slug}{Path(info['url']).suffix}"
            dest = OUT / f"cc0_{slug}.mp4"
            if dest.exists():
                continue
            try:
                time.sleep(4)
                fetch(info["url"], raw)
                subprocess.run([
                    "ffmpeg", "-v", "error", "-y", "-i", str(raw), "-t", "60", "-an",
                    "-vf", "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,fps=30",
                    "-c:v", "libx264", "-preset", "medium", "-crf", "26", "-pix_fmt", "yuv420p", str(dest),
                ], check=True, timeout=600)
            except Exception as exc:
                print(f"  skip {title}: {exc}")
                dest.unlink(missing_ok=True)
                continue
            finally:
                raw.unlink(missing_ok=True)
            out_dur = float(subprocess.run(
                ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(dest)],
                capture_output=True, text=True).stdout.strip() or 0)
            if out_dur < 8:
                print(f"  skip {title}: only {out_dur:.0f}s")
                dest.unlink(missing_ok=True)
                continue
            prev_dir = Path("ci/preview"); prev_dir.mkdir(parents=True, exist_ok=True)
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", str(min(5, out_dur / 2)), "-i", str(dest), "-frames:v", "1",
                            "-vf", "scale=270:-1", str(prev_dir / f"{dest.stem}.jpg")], check=False)
            credits.append({"file": dest.name, "title": title, "license": lic,
                            "source": info.get("descriptionurl", ""), "duration_s": round(out_dur)})
            print(f"  ok {dest.name} ({out_dur:.0f}s, {lic})")
            if len(credits) >= want:
                break
    if not credits and not (OUT / "credits.json").is_file():
        raise SystemExit("No background clips downloaded")
    store = OUT / "credits.json"
    prev = json.loads(store.read_text(encoding="utf-8")) if store.is_file() else []
    new_files = {c["file"] for c in credits}
    credits = [c for c in prev if c["file"] not in new_files and (OUT / c["file"]).is_file()] + credits
    store.write_text(json.dumps(credits, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = ["# Video nền miễn phí bản quyền", "",
             "Tải từ Wikimedia Commons, chỉ giữ file Public domain hoặc CC0. Đã cắt dọc 1080x1920, bỏ tiếng, tối đa 60 giây.",
             "", "| File | Nguồn | Giấy phép | Thời lượng |", "|---|---|---|---|"]
    lines += [f"| {c['file']} | [{c['title']}]({c['source']}) | {c['license']} | {c['duration_s']}s |" for c in credits]
    (OUT / "CREDITS.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
