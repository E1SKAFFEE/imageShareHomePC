"""
Simple link-only image sharing service.

Anyone who has the secret link can upload images and view/download all
uploaded images. No accounts, no login.

Hardening (public, write-enabled service):
  * Real image validation with Pillow (verify + full re-encode, strips EXIF
    and any disguised payload). Only JPEG / PNG / GIF / WebP are accepted.
  * Server-chosen random filenames (UUID + correct extension). The
    user-supplied filename is ignored.
  * Max file size (default 10 MB) and max image dimension (longest edge,
    default 4000 px -> downscaled).
  * Per-IP in-memory rate limiting against mass uploads.
  * Server-side request body-size limit.
  * Thumbnails (max 300 px) for a smooth gallery.

Access control: if SECRET_PATH is set, the entire app is only served under
the path prefix /{SECRET_PATH}/...  -> share exactly one link.

Run with Uvicorn, exactly 1 worker.
"""

import io
import os
import re
import time
import uuid
import threading
from collections import defaultdict
from pathlib import Path

from fastapi import FastAPI, File, UploadFile, Request, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse, Response, PlainTextResponse
from fastapi.routing import APIRouter
from PIL import Image, ImageSequence

# --------------------------------------------------------------------------- #
# Configuration (all overridable via environment / .env)
# --------------------------------------------------------------------------- #
DATA_DIR = Path(os.environ.get("DATA_DIR", "/data"))
THUMB_DIR = DATA_DIR / "thumbs"

SECRET_PATH = os.environ.get("SECRET_PATH", "").strip().strip("/")

MAX_FILE_BYTES = int(os.environ.get("MAX_FILE_BYTES", str(10 * 1024 * 1024)))   # 10 MB
MAX_DIMENSION = int(os.environ.get("MAX_DIMENSION", "4000"))                    # longest edge
THUMB_SIZE = int(os.environ.get("THUMB_SIZE", "300"))
# Max total request body the server will accept (a little above the file
# limit times a small batch, so a few images can be sent at once).
MAX_BODY_BYTES = int(os.environ.get("MAX_BODY_BYTES", str(60 * 1024 * 1024)))   # 60 MB

# Per-IP rate limit: at most RATE_MAX uploaded files per RATE_WINDOW seconds.
RATE_MAX = int(os.environ.get("RATE_MAX", "40"))
RATE_WINDOW = int(os.environ.get("RATE_WINDOW", "60"))

# Pillow format name -> file extension we store it under.
ALLOWED = {
    "JPEG": "jpg",
    "PNG": "png",
    "GIF": "gif",
    "WEBP": "webp",
}
# Reverse lookup: extension -> Pillow save format.
EXT_TO_FORMAT = {
    "jpg": "JPEG",
    "jpeg": "JPEG",
    "png": "PNG",
    "gif": "GIF",
    "webp": "WEBP",
}

# Guard against decompression-bomb images.
Image.MAX_IMAGE_PIXELS = 80_000_000

DATA_DIR.mkdir(parents=True, exist_ok=True)
THUMB_DIR.mkdir(parents=True, exist_ok=True)

# Only filenames of the shape <uuid-hex>.<ext> are ever served.
ID_RE = re.compile(r"^[0-9a-f]{32}\.(jpg|png|gif|webp)$")

# --------------------------------------------------------------------------- #
# Simple in-memory per-IP rate limiter
# --------------------------------------------------------------------------- #
_rate_lock = threading.Lock()
_rate_hits: dict[str, list[float]] = defaultdict(list)


def client_ip(request: Request) -> str:
    # Behind the Cloudflare tunnel the real visitor IP arrives here.
    cf = request.headers.get("cf-connecting-ip")
    if cf:
        return cf.split(",")[0].strip()
    xff = request.headers.get("x-forwarded-for")
    if xff:
        return xff.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def rate_check(ip: str, count: int) -> bool:
    """Return True if `count` more uploads are allowed for this IP."""
    now = time.time()
    with _rate_lock:
        hits = _rate_hits[ip]
        cutoff = now - RATE_WINDOW
        hits[:] = [t for t in hits if t > cutoff]
        if len(hits) + count > RATE_MAX:
            return False
        hits.extend([now] * count)
        return True


# --------------------------------------------------------------------------- #
# Image processing
# --------------------------------------------------------------------------- #
def process_and_store(raw: bytes) -> str:
    """
    Validate, sanitise (re-encode), optionally downscale, store the full
    image and its thumbnail. Returns the new image id (filename) or raises
    ValueError if the data is not an acceptable image.
    """
    # 1. Verify it is genuinely an image of an allowed type.
    try:
        with Image.open(io.BytesIO(raw)) as probe:
            probe.verify()
            fmt = (probe.format or "").upper()
    except Exception:
        raise ValueError("not a valid image")

    if fmt not in ALLOWED:
        raise ValueError(f"unsupported image type: {fmt or 'unknown'}")

    ext = ALLOWED[fmt]
    new_id = uuid.uuid4().hex + "." + ext
    dest = DATA_DIR / new_id
    thumb_dest = THUMB_DIR / (uuid.UUID(new_id[:32]).hex + ".jpg")

    # 2. Re-open fresh (verify() leaves the image unusable) and re-encode.
    with Image.open(io.BytesIO(raw)) as img:
        animated = getattr(img, "is_animated", False) and fmt in ("GIF", "WEBP")

        if animated:
            _save_animated(img, fmt, dest)
        else:
            _save_static(img, fmt, dest)

        # 3. Thumbnail from the first frame.
        img.seek(0)
        thumb = img.convert("RGB")
        thumb.thumbnail((THUMB_SIZE, THUMB_SIZE))
        thumb.save(thumb_dest, "JPEG", quality=82)

    return new_id


def _fit_dimension(img: Image.Image) -> Image.Image:
    w, h = img.size
    longest = max(w, h)
    if longest > MAX_DIMENSION:
        scale = MAX_DIMENSION / float(longest)
        img = img.resize((max(1, int(w * scale)), max(1, int(h * scale))))
    return img


def _save_static(img: Image.Image, fmt: str, dest: Path) -> None:
    img.seek(0) if getattr(img, "is_animated", False) else None
    work = img.convert("RGBA") if fmt in ("PNG", "WEBP", "GIF") else img.convert("RGB")
    work = _fit_dimension(work)

    if fmt == "JPEG":
        work.convert("RGB").save(dest, "JPEG", quality=88, optimize=True)
    elif fmt == "PNG":
        work.save(dest, "PNG", optimize=True)
    elif fmt == "WEBP":
        work.save(dest, "WEBP", quality=88, method=4)
    elif fmt == "GIF":
        work.convert("P", palette=Image.ADAPTIVE).save(dest, "GIF")


def _save_animated(img: Image.Image, fmt: str, dest: Path) -> None:
    frames = []
    durations = []
    for frame in ImageSequence.Iterator(img):
        f = frame.convert("RGBA")
        f = _fit_dimension(f)
        frames.append(f)
        durations.append(frame.info.get("duration", 80))

    first = frames[0]
    loop = img.info.get("loop", 0)
    if fmt == "GIF":
        first.convert("P", palette=Image.ADAPTIVE).save(
            dest, "GIF",
            save_all=True,
            append_images=[f.convert("P", palette=Image.ADAPTIVE) for f in frames[1:]],
            duration=durations, loop=loop, disposal=2,
        )
    else:  # animated WEBP
        first.save(
            dest, "WEBP",
            save_all=True, append_images=frames[1:],
            duration=durations, loop=loop, quality=85, method=4,
        )


def list_images() -> list[str]:
    """All stored image ids, newest first."""
    items = []
    for p in DATA_DIR.iterdir():
        if p.is_file() and ID_RE.match(p.name):
            items.append((p.stat().st_mtime, p.name))
    items.sort(reverse=True)
    return [name for _, name in items]


CONTENT_TYPES = {
    "jpg": "image/jpeg",
    "png": "image/png",
    "gif": "image/gif",
    "webp": "image/webp",
}


# --------------------------------------------------------------------------- #
# Routes (registered on a router so we can apply the secret prefix)
# --------------------------------------------------------------------------- #
router = APIRouter()

PREFIX = f"/{SECRET_PATH}" if SECRET_PATH else ""


def url(path: str) -> str:
    return f"{PREFIX}{path}"


PAGE = """<!DOCTYPE html>
<html lang="de">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Bilder teilen</title>
<style>
  :root {{ color-scheme: light dark; }}
  * {{ box-sizing: border-box; }}
  body {{ font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
         margin: 0; padding: 16px; max-width: 1000px; margin-inline: auto; }}
  h1 {{ font-size: 1.3rem; }}
  .upload {{ border: 2px dashed #888; border-radius: 12px; padding: 18px;
            text-align: center; margin-bottom: 20px; }}
  .upload input[type=file] {{ width: 100%; margin-bottom: 12px; }}
  button {{ font-size: 1rem; padding: 10px 18px; border: 0; border-radius: 8px;
           background: #2563eb; color: #fff; cursor: pointer; }}
  button:disabled {{ opacity: .6; }}
  .grid {{ display: grid; gap: 8px;
          grid-template-columns: repeat(auto-fill, minmax(110px, 1fr)); }}
  .grid a {{ display: block; aspect-ratio: 1; overflow: hidden; border-radius: 8px;
            background: #0001; }}
  .grid img {{ width: 100%; height: 100%; object-fit: cover; display: block; }}
  .muted {{ color: #888; font-size: .9rem; }}
</style>
</head>
<body>
  <h1>Bilder teilen</h1>
  <form class="upload" action="{upload_action}" method="post" enctype="multipart/form-data">
    <input type="file" name="files" accept="image/jpeg,image/png,image/gif,image/webp" multiple required>
    <div><button type="submit">Hochladen</button></div>
    <p class="muted">JPEG · PNG · GIF · WebP · max. {max_mb} MB pro Bild</p>
  </form>
  <div class="grid">
    {gallery}
  </div>
  {empty}
</body>
</html>
"""


@router.get("/", response_class=HTMLResponse)
def index():
    ids = list_images()
    cells = "".join(
        f'<a href="{url("/image/" + i)}" target="_blank" rel="noopener">'
        f'<img loading="lazy" src="{url("/thumb/" + i)}" alt=""></a>'
        for i in ids
    )
    empty = "" if ids else '<p class="muted">Noch keine Bilder. Lade das erste hoch!</p>'
    return PAGE.format(
        upload_action=url("/upload"),
        max_mb=MAX_FILE_BYTES // (1024 * 1024),
        gallery=cells,
        empty=empty,
    )


@router.post("/upload")
async def upload(request: Request, files: list[UploadFile] = File(...)):
    ip = client_ip(request)
    if not rate_check(ip, max(1, len(files))):
        raise HTTPException(status_code=429, detail="Zu viele Uploads. Bitte kurz warten.")

    saved = 0
    for f in files:
        raw = await f.read()
        if not raw:
            continue
        if len(raw) > MAX_FILE_BYTES:
            raise HTTPException(status_code=413,
                                detail=f"Datei zu groß (max {MAX_FILE_BYTES // (1024*1024)} MB).")
        try:
            process_and_store(raw)
            saved += 1
        except ValueError:
            # Silently skip non-image junk; could also 400. We keep going so a
            # valid batch isn't blocked by one bad file.
            continue

    return RedirectResponse(url=url("/"), status_code=303)


@router.get("/image/{image_id}")
def get_image(image_id: str):
    if not ID_RE.match(image_id):
        raise HTTPException(status_code=404, detail="Not found")
    p = DATA_DIR / image_id
    if not p.is_file():
        raise HTTPException(status_code=404, detail="Not found")
    ext = image_id.rsplit(".", 1)[1]
    return Response(content=p.read_bytes(), media_type=CONTENT_TYPES[ext])


@router.get("/thumb/{image_id}")
def get_thumb(image_id: str):
    if not ID_RE.match(image_id):
        raise HTTPException(status_code=404, detail="Not found")
    thumb = THUMB_DIR / (image_id[:32] + ".jpg")
    if not thumb.is_file():
        # Fall back to full image if a thumb is somehow missing.
        full = DATA_DIR / image_id
        if full.is_file():
            ext = image_id.rsplit(".", 1)[1]
            return Response(content=full.read_bytes(), media_type=CONTENT_TYPES[ext])
        raise HTTPException(status_code=404, detail="Not found")
    return Response(content=thumb.read_bytes(), media_type="image/jpeg")


# --------------------------------------------------------------------------- #
# App + body-size middleware
# --------------------------------------------------------------------------- #
app = FastAPI(title="imageshare", docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def limit_body_size(request: Request, call_next):
    cl = request.headers.get("content-length")
    if cl is not None:
        try:
            if int(cl) > MAX_BODY_BYTES:
                return PlainTextResponse("Request too large", status_code=413)
        except ValueError:
            pass
    return await call_next(request)


# Health check (always at root, no secret) for container/orchestration.
@app.get("/healthz", include_in_schema=False)
def healthz():
    return PlainTextResponse("ok")


if SECRET_PATH:
    app.include_router(router, prefix=PREFIX)

    @app.get("/", include_in_schema=False)
    def root_locked():
        # Don't reveal anything at the bare root.
        raise HTTPException(status_code=404, detail="Not found")
else:
    app.include_router(router)
