"""Self-hosted image CAPTCHA (no third-party service, no external keys).

A challenge is a random code drawn into a distorted PNG, so the response holds no answer text. The signed token carries
a keyed hash of the code, expires after 10 minutes and can be used once (the marker is kept in the database). A raster
image still yields to good OCR: for stronger bot protection, a provider such as Cloudflare Turnstile or hCaptcha
can replace this module without changing the API shape.
"""
import base64
import hashlib
import hmac
import io
import random
import secrets
from dataclasses import dataclass

from django.conf import settings
from django.core import signing
from PIL import Image, ImageDraw, ImageFont

from . import quota

ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O, 1/I
LENGTH = 5
MAX_AGE = 600
SALT = "bicma.captcha.v2"  # v2: tokens issued with the old SVG images are refused


@dataclass
class Challenge:
    token: str
    image: str  # data: URL of a PNG
    code: str  # never sent to clients; used by tests


def _digest(nonce: str, code: str, binder: str) -> str:
    return hmac.new(settings.SECRET_KEY.encode(), f"{nonce}:{binder}:{code}".encode(), hashlib.sha256).hexdigest()


def _render(code: str) -> str:
    rnd = random.SystemRandom()
    w, h = 340, 120  # twice the displayed size
    img = Image.new("RGB", (w, h), "#f6efe4")
    draw = ImageDraw.Draw(img)
    for _ in range(6):
        points = [(rnd.randint(0, w), rnd.randint(0, h)) for _ in range(3)]
        draw.line(points, fill=rnd.choice(["#b08968", "#8d6e63", "#a1887f", "#c9a27e"]), width=rnd.randint(2, 4))
    step = (w - 48) // LENGTH
    for i, ch in enumerate(code):
        tile = Image.new("RGBA", (90, 90))
        ImageDraw.Draw(tile).text((45, 45), ch, font=ImageFont.load_default(size=rnd.randint(56, 68)), anchor="mm",
                                  fill=rnd.choice(["#5d2a0b", "#803007", "#3b2a1a", "#1f4e5f"]), stroke_width=1)
        tile = tile.rotate(rnd.randint(-22, 22), resample=Image.Resampling.BICUBIC)
        img.paste(tile, (8 + i * step + rnd.randint(-4, 4), 15 + rnd.randint(-10, 10)), tile)
    for _ in range(120):
        x, y = rnd.randint(0, w), rnd.randint(0, h)
        draw.ellipse((x, y, x + 3, y + 3), fill="#8d6e63")
    out = io.BytesIO()
    img.save(out, "PNG")
    return "data:image/png;base64," + base64.b64encode(out.getvalue()).decode()


def new_challenge(binder: str = "") -> Challenge:
    """`binder` is the browser's cookie value: the answer is only accepted together with it."""
    code = "".join(secrets.choice(ALPHABET) for _ in range(LENGTH))
    nonce = secrets.token_urlsafe(9)
    token = signing.dumps({"n": nonce, "h": _digest(nonce, code, binder)}, salt=SALT)
    return Challenge(token=token, image=_render(code), code=code)


def verify(token: str, answer: str, binder: str = "") -> bool:
    """True only for a correct answer to an unexpired, never-before-attempted challenge."""
    try:
        data = signing.loads(str(token or ""), salt=SALT, max_age=MAX_AGE)
    except signing.BadSignature:
        return False
    quota.purge()
    if quota.take(f"captcha:{data['n']}", 1, MAX_AGE + 60):  # one attempt per challenge
        return False
    given = "".join(str(answer or "").split()).upper()
    return hmac.compare_digest(data["h"], _digest(data["n"], given, binder))
