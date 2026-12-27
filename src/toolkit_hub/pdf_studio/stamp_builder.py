from __future__ import annotations

import io
from PIL import Image, ImageDraw, ImageFont

STAMP_COLOR_PRESETS: dict[str, tuple[int, int, int]] = {
    "red": (220, 0, 0),
    "blue": (29, 78, 216),
    "green": (22, 101, 52),
    "navy": (15, 23, 42),
    "slate": (71, 85, 105),
}


def parse_stamp_color(color: str | tuple[int, int, int]) -> tuple[int, int, int]:
    """Resolve a color preset name, '#RRGGBB' hex string, or RGB tuple.

    @param color Preset key ('red', 'blue', 'green', 'navy', 'slate'), hex string, or RGB tuple.
    @returns Normalized (r, g, b) tuple of 0..255 integers.
    """
    if isinstance(color, tuple) and len(color) == 3:
        return tuple(max(0, min(255, int(c))) for c in color)  # type: ignore[return-value]
    key = str(color or "red").strip().lower()
    if key in STAMP_COLOR_PRESETS:
        return STAMP_COLOR_PRESETS[key]
    if key.startswith("#") and len(key) == 7:
        try:
            return (int(key[1:3], 16), int(key[3:5], 16), int(key[5:7], 16))
        except ValueError:
            pass
    return STAMP_COLOR_PRESETS["red"]


# [1] Builder Pattern: assemble transparent double-ring endorsement stamps strictly in memory
class CircularStampBuilder:
    """Fluent builder generating transparent circular PNG endorsement stamps via Pillow.

    Eliminates disk temp files from the legacy endorser script and dynamically
    scales typography so longer stamp labels fit cleanly inside the inner ring.
    """

    def __init__(self) -> None:
        self._text: str = "ENDORSED"
        self._size: int = 240
        self._font_size: int = 34
        self._border_width: int = 6
        self._color: tuple[int, int, int] = STAMP_COLOR_PRESETS["red"]
        self._rotation: int = -25

    # [2] Builder Pattern: fluent configuration setters
    def with_text(self, text: str) -> "CircularStampBuilder":
        """Set stamp text (converted to uppercase at render time)."""
        cleaned = (text or "").strip()
        if not cleaned:
            raise ValueError("Stamp text is required")
        self._text = cleaned
        return self

    def with_color(self, color: str | tuple[int, int, int]) -> "CircularStampBuilder":
        """Set stamp ink color from a preset name, hex string, or RGB tuple."""
        self._color = parse_stamp_color(color)
        return self

    def with_rotation(self, degrees: int) -> "CircularStampBuilder":
        """Set stamp rotation in degrees (negative rotates clockwise)."""
        self._rotation = max(-180, min(180, int(degrees)))
        return self

    def with_size(self, size: int, font_size: int = 34) -> "CircularStampBuilder":
        """Set canvas pixel diameter and target font size."""
        self._size = max(120, min(600, int(size)))
        self._font_size = max(12, min(96, int(font_size)))
        return self

    @staticmethod
    def _load_font(font_size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
        """Load a scalable TrueType font with graceful cross-platform fallback."""
        for candidate in ("arial.ttf", "DejaVuSans-Bold.ttf", "DejaVuSans.ttf"):
            try:
                return ImageFont.truetype(candidate, font_size)
            except OSError:
                continue
        return ImageFont.load_default()

    # [3] Builder Pattern: render final transparent RGBA PNG bytes into memory
    def build_png_bytes(self) -> bytes:
        """Render the circular double-ring stamp into transparent PNG bytes.

        @returns Raw PNG image bytes ready for browser preview or PDF overlay.
        """
        size = self._size
        border = self._border_width
        rgba_color = (*self._color, 235)

        image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)

        draw.ellipse([border, border, size - border, size - border], outline=rgba_color, width=border)
        inner_margin = border + 10
        draw.ellipse(
            [inner_margin, inner_margin, size - inner_margin, size - inner_margin],
            outline=rgba_color,
            width=2,
        )

        label = self._text.upper()
        max_text_width = size - (inner_margin * 2) - 18
        chosen_font = self._load_font(self._font_size)
        for sz in range(self._font_size, 11, -2):
            candidate_font = self._load_font(sz)
            bbox = draw.textbbox((0, 0), label, font=candidate_font)
            if (bbox[2] - bbox[0]) <= max_text_width:
                chosen_font = candidate_font
                break

        bbox = draw.textbbox((0, 0), label, font=chosen_font)
        text_w = bbox[2] - bbox[0]
        text_h = bbox[3] - bbox[1]
        tx = (size - text_w) // 2 - bbox[0]
        ty = (size - text_h) // 2 - bbox[1]
        draw.text((tx, ty), label, font=chosen_font, fill=rgba_color)

        rotated = image.rotate(self._rotation, expand=True, resample=Image.Resampling.BICUBIC)
        buf = io.BytesIO()
        rotated.save(buf, format="PNG")
        return buf.getvalue()
