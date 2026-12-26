"""Download CC0 tracks from the FreePD archive mirror and verify each is real audio.

FreePD music is CC0 1.0 (public domain): free for commercial use, no attribution
required, redistribution allowed. freepd.com closed in 2025; this uses the
community mirror at https://a.ocv.me/pub/stuff/music/freepd/.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import urllib.parse
import urllib.request
from pathlib import Path

BASE = "https://a.ocv.me/pub/stuff/music/freepd/"
# folder -> name prefix the bot's music agent looks for
FOLDERS = {"chill": "lofi", "romantic": "piano_sad"}
OUT = Path("assets/backgrounds/audio")
UA = {"User-Agent": "Mozilla/5.0 (threads-video-bot CC0 music fetch)"}


def get(url: str) -> bytes:
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=60) as resp:
        return resp.read()


def duration(path: Path) -> float:
    res = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(path)],
        capture_output=True, text=True,
    )
    try:
        return float(res.stdout.strip())
    except ValueError:
        return 0.0


def main() -> None:
    per_folder = int(os.environ.get("PER_FOLDER", "4"))
    OUT.mkdir(parents=True, exist_ok=True)
    credits = []
    for folder, prefix in FOLDERS.items():
        html = get(BASE + folder + "/").decode("utf-8", "replace")
        names = sorted({urllib.parse.unquote(m) for m in re.findall(r'href="([^"?#]+\.mp3)"', html)})
        names = [n.rsplit("/", 1)[-1] for n in names]
        print(f"{folder}: {len(names)} mp3 found")
        kept = 0
        for name in names:
            if kept >= per_folder:
                break
            slug = re.sub(r"[^a-z0-9]+", "_", Path(name).stem.lower()).strip("_")
            dest = OUT / f"{prefix}_freepd_{slug}.mp3"
            url = BASE + folder + "/" + urllib.parse.quote(name)
            try:
                dest.write_bytes(get(url))
            except Exception as exc:
                print(f"  skip {name}: {exc}")
                continue
            dur = duration(dest)
            if dur < 45 or dur > 900:
                print(f"  skip {name}: duration {dur:.0f}s")
                dest.unlink(missing_ok=True)
                continue
            kept += 1
            credits.append({"file": dest.name, "title": Path(name).stem, "folder": folder,
                            "source": url, "license": "CC0 1.0 (FreePD)", "duration_s": round(dur)})
            print(f"  ok {dest.name} ({dur:.0f}s)")
    if not credits:
        raise SystemExit("No tracks downloaded")
    lines = ["# Nhạc nền CC0", "",
             "Nguồn: FreePD (freepd.com, đã đóng 2025), bản lưu tại https://a.ocv.me/pub/stuff/music/freepd/.",
             "Giấy phép: CC0 1.0 Universal (public domain), dùng thương mại, không cần ghi nguồn, được phân phối lại.",
             "", "| File | Bài | Thư mục | Thời lượng |", "|---|---|---|---|"]
    lines += [f"| {c['file']} | {c['title']} | {c['folder']} | {c['duration_s']}s |" for c in credits]
    (OUT / "CREDITS.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (OUT / "credits.json").write_text(json.dumps(credits, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
