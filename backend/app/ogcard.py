"""Imagen 1200x630 que muestran WhatsApp, Telegram, etc. al compartir una lista."""
import io

from PIL import Image, ImageDraw, ImageFont, ImageOps

from . import images

W, H = 1200, 630
BRAND = "Concedido"
SLOGAN = "Tu deseo, mi regalo"
BG = (246, 244, 240)
TEXT = (31, 29, 26)
MUTED = (107, 102, 94)
ACCENT = (194, 65, 12)
LINE = (228, 224, 216)


FONT_DIR = "/usr/share/fonts/truetype/dejavu"


def _font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    try:
        return ImageFont.truetype(f"{FONT_DIR}/{name}", size)
    except OSError:
        # sin DejaVu instalada: fuente interna de Pillow (sin acentos)
        return ImageFont.load_default(size=size)


def _initials_color(username: str) -> tuple[int, int, int]:
    h = 0
    for c in username:
        h = (h * 31 + ord(c)) % 360
    # hsl(h, 45%, 45%) -> rgb
    import colorsys
    r, g, b = colorsys.hls_to_rgb(h / 360, 0.45, 0.45)
    return int(r * 255), int(g * 255), int(b * 255)


def _circle(img: Image.Image, size: int) -> Image.Image:
    img = ImageOps.fit(img.convert("RGB"), (size, size), Image.Resampling.LANCZOS)
    mask = Image.new("L", (size * 4, size * 4), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size * 4 - 1, size * 4 - 1), fill=255)
    mask = mask.resize((size, size), Image.Resampling.LANCZOS)
    out = Image.new("RGBA", (size, size))
    out.paste(img, (0, 0), mask)
    return out


def _avatar(user, size: int) -> Image.Image:
    if user.avatar_filename:
        try:
            return _circle(Image.open(images.path_for(user.avatar_filename)), size)
        except Exception:
            pass
    base = Image.new("RGB", (size, size), _initials_color(user.username))
    name = (user.display_name or user.username).strip()
    ini = "".join(p[0] for p in name.split()[:2]).upper() or "?"
    d = ImageDraw.Draw(base)
    f = _font(int(size * 0.4))
    box = d.textbbox((0, 0), ini, font=f)
    d.text(((size - (box[2] - box[0])) / 2 - box[0], (size - (box[3] - box[1])) / 2 - box[1]), ini,
           font=f, fill=(255, 255, 255))
    return _circle(base, size)


def _fit_text(d: ImageDraw.ImageDraw, text: str, max_w: int, start: int, min_size: int) -> tuple[str, ImageFont.FreeTypeFont]:
    size = start
    while size > min_size:
        f = _font(size, bold=True)
        if d.textlength(text, font=f) <= max_w:
            return text, f
        size -= 4
    f = _font(min_size, bold=True)
    while text and d.textlength(text + "...", font=f) > max_w:
        text = text[:-1]
    return text.rstrip() + "...", f


def render(user, wish_count: int, wish_images: list[str]) -> bytes:
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)

    # franja superior
    d.rectangle((0, 0, W, 14), fill=ACCENT)

    av = 220
    img.paste(_avatar(user, av), (80, 90), _avatar(user, av))

    x = 80 + av + 56
    max_w = W - x - 70
    d.text((x, 112), "Lista de deseos de", font=_font(32), fill=MUTED)
    name, f = _fit_text(d, (user.display_name or user.username).strip(), max_w, 76, 44)
    d.text((x, 160), name, font=f, fill=TEXT)
    count = "1 deseo" if wish_count == 1 else f"{wish_count} deseos"
    d.text((x, 262), f"{count}  \u00b7  reserv\u00e1 un regalo sin repetir", font=_font(28), fill=MUTED)

    # fotos de productos
    thumbs = []
    for fn in wish_images[:4]:
        try:
            t = Image.open(images.path_for(fn))
            thumbs.append(ImageOps.fit(t.convert("RGB"), (170, 170), Image.Resampling.LANCZOS))
        except Exception:
            continue
    y = 380
    if thumbs:
        tx = 80
        for t in thumbs:
            d.rounded_rectangle((tx - 2, y - 2, tx + 172, y + 172), radius=18, fill=LINE)
            mask = Image.new("L", (170, 170), 0)
            ImageDraw.Draw(mask).rounded_rectangle((0, 0, 169, 169), radius=16, fill=255)
            img.paste(t, (tx, y), mask)
            tx += 194
    else:
        d.line((80, y + 20, W - 80, y + 20), fill=LINE, width=2)

    # marca
    brand_f = _font(34, bold=True)
    bw = d.textlength(BRAND, font=brand_f)
    d.text((W - 80 - bw, H - 88), BRAND, font=brand_f, fill=ACCENT)
    slogan_f = _font(22)
    sw = d.textlength(SLOGAN, font=slogan_f)
    d.text((W - 80 - sw, H - 48), SLOGAN, font=slogan_f, fill=MUTED)

    out = io.BytesIO()
    img.save(out, "JPEG", quality=86, optimize=False, progressive=True)
    return out.getvalue()
