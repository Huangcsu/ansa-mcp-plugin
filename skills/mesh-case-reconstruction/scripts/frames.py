"""Extract local inline Markdown images without fetching links or re-encoding originals."""
import argparse
import base64
import hashlib
import json
import re
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("note", type=Path)
parser.add_argument("output", type=Path)
args = parser.parse_args()
note = args.note.read_text(encoding="utf-8-sig")
matches = re.finditer(r"!\[([^\]\n]*)\]\(data:image/[\w.+-]+;base64,([^)]+)\)", note)
seen, rows = {}, []
for match in matches:
    caption, data = match.groups()
    raw = base64.b64decode("".join(data.split()), validate=True)
    digest = hashlib.sha256(raw).hexdigest()
    if digest not in seen:
        with Image.open(BytesIO(raw)) as im:
            ext = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp"}[im.format]
            im.verify()
        if not seen:
            args.output.mkdir(parents=True, exist_ok=False)
        name = f"{len(seen)+1:03d}.{ext}"
        (args.output / name).write_bytes(raw)
        seen[digest] = name
    rows.append(dict(file=seen[digest], caption=caption, sha256=digest))
if not rows:
    parser.error("没有内嵌图。检查本地附件、资源引用或原视频，不能用链接代替看图。")
(args.output / "frames.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf8")
names = list(seen.values())
for start in range(0, len(names), 8):
    batch = names[start:start+8]
    sheet = Image.new("RGB", (1200, 375*((len(batch)+1)//2)), "#eef1f5")
    draw = ImageDraw.Draw(sheet)
    for i, name in enumerate(batch):
        x, y = i % 2 * 600, i // 2 * 375
        with Image.open(args.output / name) as im:
            im.thumbnail((590, 340))
            sheet.paste(im, (x+5, y+4))
        draw.text((x+8, y+346), name, fill="black")
    sheet.save(args.output / f"sheet-{start//8+1:02d}.jpg", quality=90)
print(f"{len(rows)} references, {len(names)} unique images")
