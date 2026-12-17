"""程序图标：用代码画，免得携带图片资源。"""

from __future__ import annotations

from PIL import Image, ImageDraw


def make_icon(size: int = 64) -> Image.Image:
    scale = 4  # 先画大图再缩小，边缘更平滑
    s = size * scale
    image = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((0, 0, s - 1, s - 1), radius=s // 5, fill=(7, 193, 96, 255))
    margin = s * 0.2
    width = max(2, s // 14)
    draw.ellipse((margin, margin, s - margin, s - margin), outline="white", width=width)
    center = s / 2
    draw.line((center, center, center, s * 0.31), fill="white", width=width)
    draw.line((center, center, s * 0.65, center), fill="white", width=width)
    return image.resize((size, size), Image.LANCZOS)


def save_ico(path: str) -> None:
    make_icon(256).save(path, format="ICO", sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (256, 256)])
