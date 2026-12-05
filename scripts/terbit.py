#!/usr/bin/env python3
"""Terbitkan satu artikel dari src/ (satu HTML + satu JPG)."""
import html, io, json, re, sys
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote
from PIL import Image, ImageDraw, ImageFilter, ImageOps

SITE = "https://hnf-nulis.github.io/ku/"
LIMIT_PNG, LIMIT_JPG = 100_000, 50_000

class Stop(Exception):
    pass

class Head(HTMLParser):
    def __init__(self):
        super().__init__()
        self.title, self.meta, self._in, self._done = "", {}, False, False
    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "title" and not self._done:
            self._in = True
        if tag == "meta" and a.get("name") and a.get("content"):
            self.meta[a["name"].lower()] = a["content"].strip()
    def handle_endtag(self, tag):
        if tag == "title" and self._in:
            self._in, self._done = False, True
    def handle_data(self, data):
        if self._in:
            self.title += data

def compose(img, W, H):
    # latar: potong "cover", blur, gelapkan
    bg = ImageOps.fit(img, (W, H), Image.LANCZOS).filter(ImageFilter.GaussianBlur(W / 60))
    bg = Image.blend(bg, Image.new("RGB", (W, H)), 0.16)
    s = min(H / img.height, W / img.width)
    fw, fh = round(img.width * s), round(img.height * s)
    x, y = (W - fw) // 2, (H - fh) // 2
    mask = Image.new("L", (W, H))
    ImageDraw.Draw(mask).rectangle((x, y, x + fw - 1, y + fh - 1), fill=90)
    bg.paste((0, 0, 0), (0, 0), mask.filter(ImageFilter.GaussianBlur(H * 0.025)))
    bg.paste(img.resize((fw, fh), Image.LANCZOS), (x, y))
    return bg

def make_png(img):
    for sc in (1, 0.9, 0.8, 0.7, 0.6, 0.5):
        W, H = round(1200 * sc), round(630 * sc)
        canvas = compose(img, W, H)
        for colors in (256, 192, 128, 64, 48, 32, 24, 16):
            buf = io.BytesIO()
            canvas.quantize(colors, method=Image.Quantize.MEDIANCUT,
                            dither=Image.Dither.FLOYDSTEINBERG if colors >= 128 else Image.Dither.NONE
                            ).save(buf, "PNG", optimize=True)
            if buf.tell() <= LIMIT_PNG:
                return buf.getvalue(), W, H
    raise Stop("PNG tidak bisa di bawah 100 KB.")

def make_jpg(img):
    cap = min(1, 1200 / img.height)
    for sc in (1, 0.85, 0.7, 0.6, 0.5, 0.4, 0.3):
        small = img.resize((max(1, round(img.width * cap * sc)), max(1, round(img.height * cap * sc))), Image.LANCZOS)
        for q in range(92, 49, -3):
            buf = io.BytesIO()
            small.save(buf, "JPEG", quality=q, optimize=True, progressive=True)
            if buf.tell() <= LIMIT_JPG:
                return buf.getvalue()
    raise Stop("JPG tidak bisa di bawah 50 KB.")

def add_og(text, title, name, w, h):
    end = re.search(r"</head\s*>", text, re.I)
    if not end:
        raise Stop("HTML tidak punya </head>.")
    head = re.sub(r"[ \t]*<meta\b[^>]*?\bproperty\s*=\s*[\"']og:(?:type|title|url|image(?::width|:height)?)[\"'][^>]*>[ \t]*\r?\n?",
                  "", text[:end.start()], flags=re.I)
    base = SITE + "artikel/"
    tags = [("type", "article"), ("title", title), ("url", base + quote(name) + ".html"),
            ("image", base + "og/" + quote(name) + ".png"), ("image:width", w), ("image:height", h)]
    block = "".join(f'  <meta property="og:{k}" content="{html.escape(str(v))}">\n' for k, v in tags)
    return head + block + text[end.start():]

def key(url):
    return re.sub(r"\.html?$", "", url.rsplit("/", 1)[-1], flags=re.I).lower()

def run(root):
    src = root / "src"
    files = [p for p in src.glob("*") if p.is_file() and not p.name.startswith(".")] if src.is_dir() else []
    if not files:
        print("src/ kosong, tidak ada yang diproses.")
        return
    pages = [p for p in files if p.suffix.lower() in (".html", ".htm")]
    pics = [p for p in files if p.suffix.lower() in (".jpg", ".jpeg")]
    if len(files) != 2 or len(pages) != 1 or len(pics) != 1:
        raise Stop("src/ harus berisi tepat satu HTML dan satu JPG. Isi sekarang: " + ", ".join(p.name for p in files))
    page, pic = pages[0], pics[0]
    name, art = page.stem, root / "artikel"

    for folder in (art, art / "og", art / "cover"):
        if folder.is_dir():
            for p in folder.iterdir():
                if p.is_file() and p.stem.lower() == name.lower():
                    raise Stop(f"Nama sudah dipakai: {p.relative_to(root)}")
    catalog = root / "catalog.jsonl"
    old = catalog.read_bytes() if catalog.exists() else b""
    for line in old.decode("utf-8-sig").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            try:
                url = json.loads(line)["url"]
            except (ValueError, KeyError, TypeError):
                raise Stop("Baris rusak di catalog.jsonl: " + line)
            if key(url) == name.lower():
                raise Stop("Nama sudah ada di catalog.jsonl: " + url)

    text = page.read_bytes().decode("utf-8-sig")
    head = Head()
    head.feed(text)
    title = " ".join(head.title.split())
    if not title:
        raise Stop("HTML tidak punya <title>.")

    with Image.open(pic) as im:
        img = ImageOps.exif_transpose(im).convert("RGB")
    png, w, h = make_png(img)
    jpg = make_jpg(img)
    new_page = add_og(text, title, name, w, h)

    entry = {"url": name + ".html", "title": title, "category": pic.stem,
             "cover": f"cover/{name}.jpg",
             "date": datetime.now(timezone(timedelta(hours=7))).date().isoformat()}
    for field in ("author", "description"):
        if head.meta.get(field):
            entry[field] = head.meta[field]

    # semua pemeriksaan lolos, baru menulis
    (art / "og").mkdir(parents=True, exist_ok=True)
    (art / "cover").mkdir(exist_ok=True)
    (art / "og" / f"{name}.png").write_bytes(png)
    (art / "cover" / f"{name}.jpg").write_bytes(jpg)
    (art / f"{name}.html").write_bytes(new_page.encode("utf-8"))
    sep = b"" if not old or old.endswith(b"\n") else b"\n"
    line = json.dumps(entry, ensure_ascii=False, separators=(",", ":"))
    catalog.write_bytes(old + sep + line.encode("utf-8") + b"\n")
    page.unlink()
    pic.unlink()
    print(f"Terbit: {name} | PNG {len(png)} B ({w}x{h}) | JPG {len(jpg)} B\n{line}")

if __name__ == "__main__":
    try:
        run(Path(sys.argv[1] if len(sys.argv) > 1 else "."))
    except (Stop, UnicodeDecodeError, OSError) as e:
        print(f"::error::Proses dihentikan. {e}")
        sys.exit(1)
