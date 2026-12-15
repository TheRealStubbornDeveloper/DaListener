from __future__ import annotations

from io import BytesIO
from struct import unpack_from


LABELS = {
    "paused": "Paused",
    "waiting": "Listening",
    "playing": "Audio detected",
    "recording": "Recording speech",
}
COLORS = {
    "paused": "#aab4cc",
    "waiting": "#68e0d0",
    "playing": "#ffd385",
    "recording": "#ff7692",
}


def activity(enabled: bool, state: dict) -> str:
    if not enabled:
        return "paused"
    if state.get("transcribing"):
        return "recording"
    return "playing" if state.get("audible") else "waiting"


def _badge(image, state: str, x: int, y: int, size: int) -> None:
    from PIL import ImageDraw

    draw = ImageDraw.Draw(image)
    draw.ellipse((x, y, x + size, y + size), fill="#0f1830")
    pad = max(1, size // 9)
    draw.ellipse((x + pad, y + pad, x + size - pad, y + size - pad), fill=COLORS[state])
    def point(px, py):
        return x + size * px, y + size * py

    ink = "#17213a"
    if state == "recording":
        draw.ellipse((*point(.35, .35), *point(.65, .65)), fill=ink)
    elif state == "playing":
        draw.polygon([point(.38, .29), point(.73, .5), point(.38, .72)], fill=ink)
    elif state == "waiting":
        draw.line([point(.25, .51), point(.43, .68), point(.73, .34)], fill=ink, width=max(2, size // 10))
    else:
        draw.rounded_rectangle((*point(.32, .31), *point(.45, .69)), radius=1, fill=ink)
        draw.rounded_rectangle((*point(.55, .31), *point(.68, .69)), radius=1, fill=ink)


def brand_image(size: int, state: str | None = None, *, overlay: bool = False):
    from PIL import Image, ImageDraw

    canvas = 128
    image = Image.new("RGBA", (canvas, canvas))
    if overlay and state:
        _badge(image, state, 5, 5, 117)
        return image.resize((size, size), Image.Resampling.LANCZOS)
    backdrop = Image.new("RGBA", (canvas, canvas))
    gradient = ImageDraw.Draw(backdrop)
    for y in range(canvas):
        ratio = y / (canvas - 1)
        gradient.line((0, y, canvas, y), fill=(int(34 - ratio * 15), int(53 - ratio * 26), int(89 - ratio * 36), 255))
    mask = Image.new("L", (canvas, canvas))
    ImageDraw.Draw(mask).rounded_rectangle((3, 3, 124, 124), radius=30, fill=255)
    image.paste(backdrop, mask=mask)
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((4, 4, 123, 123), radius=30, outline="#4c628c", width=2)
    for x, height, color in ((28, 31, "#69e2d0"), (46, 55, "#8aebd7"), (64, 78, "#bcffed"),
                             (82, 53, "#8aebd7"), (100, 28, "#69e2d0")):
        draw.rounded_rectangle((x - 6, 64 - height // 2, x + 6, 64 + height // 2), radius=6, fill=color)
    if state:
        _badge(image, state, 78, 78, 49)
    return image.resize((size, size), Image.Resampling.LANCZOS)


def native_icon(size: int, state: str | None = None, *, overlay: bool = False):
    import ctypes

    with BytesIO() as data:
        brand_image(size, state, overlay=overlay).save(data, format="ICO", sizes=[(size, size)], bitmap_format="bmp")
        icon = data.getvalue()
    length, offset = unpack_from("<II", icon, 14)
    image = ctypes.create_string_buffer(icon[offset:offset + length])
    create = ctypes.windll.user32.CreateIconFromResourceEx
    create.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32, ctypes.c_int, ctypes.c_int, ctypes.c_uint32]
    create.restype = ctypes.c_void_p
    return create(image, length, True, 0x30000, size, size, 0)
