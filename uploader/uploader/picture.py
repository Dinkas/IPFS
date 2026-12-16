"""Берёт фотографию с диска, подгоняет под размер, перекрашивает и рисует рамку.

Свой файл нужно положить рядом с этим модулем и назвать photo.jpg
(подойдут ещё photo.jpeg и photo.png).
"""
import io
import os
from enum import Enum

from PIL import Image


class Tint(str, Enum):
    orange = "orange"
    blue = "blue"
    yellow = "yellow"


TINTS = tuple(item.value for item in Tint)
FRAME_COLORS = {
    "orange": (255, 140, 0),
    "blue": (30, 90, 230),
    "yellow": (250, 220, 0),
}


def photo_path() -> str:
    chosen = os.getenv("PHOTO_PATH")
    if chosen:
        return chosen
    folder = os.path.dirname(os.path.abspath(__file__))
    for name in ("photo.jpg", "photo.jpeg", "photo.png"):
        path = os.path.join(folder, name)
        if os.path.exists(path):
            return path
    return os.path.join(folder, "photo.jpg")


def make_png(path: str, width: int = 800, height: int = 600, tint: str = "orange") -> bytes:
    if tint not in TINTS:
        raise ValueError(f"tint должен быть одним из: {', '.join(TINTS)}")
    if width <= 0 or height <= 0:
        raise ValueError("width и height должны быть больше нуля")

    image = Image.open(path).convert("RGB")
    # рамка внутри заданного размера, чтобы ширина и высота на странице совпали с файлом
    border = max(2, min(width, height) // 12)
    inner_width = max(1, width - 2 * border)
    inner_height = max(1, height - 2 * border)
    image = image.resize((inner_width, inner_height))
    image = _tint(image, tint)

    framed = Image.new("RGB", (width, height), FRAME_COLORS[tint])
    framed.paste(image, (border, border))

    buffer = io.BytesIO()
    framed.save(buffer, format="PNG")
    return buffer.getvalue()


def _tint(image: Image.Image, tint: str) -> Image.Image:
    # 0.45 значит: почти наполовину смешать фото с выбранным цветом, иначе сдвиг едва заметен
    overlay = Image.new("RGB", image.size, FRAME_COLORS[tint])
    return Image.blend(image, overlay, 0.45)
