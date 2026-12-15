"""Generate a crisp multi-resolution -style LatchCrew icon (latchcrew.ico)."""
from pathlib import Path
from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent / "latchcrew.ico"
SIZE = 512

img = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
draw = ImageDraw.Draw(img)

# Deep obsidian rounded squircle background
pad = 24
draw.rounded_rectangle([pad, pad, SIZE - pad, SIZE - pad], radius=112, fill=(11, 15, 28, 255))

# Subtle inner elevated surface
inner = 42
draw.rounded_rectangle([inner, inner, SIZE - inner, SIZE - inner], radius=96, fill=(20, 26, 46, 255))

# 4-quadrant luminous Turn Bezel ring (LatchCrew Amber, LatchCrew Cyan, Gemini Violet, LatchCrew Mint)
ring_box = [48, 48, SIZE - 48, SIZE - 48]
w = 18
draw.arc(ring_box, start=225, end=315, fill=(168, 85, 247, 255), width=w)   # Top: Violet (Gemini)
draw.arc(ring_box, start=315, end=45,  fill=(56, 189, 248, 255), width=w)   # Right: Cyan (LatchCrew)
draw.arc(ring_box, start=45,  end=135, fill=(34, 197, 94, 255),  width=w)   # Bottom: Mint (LatchCrew)
draw.arc(ring_box, start=135, end=225, fill=(245, 158, 11, 255), width=w)   # Left: Amber (LatchCrew)

# Centered geometric LatchCrew diamond latch mark
cx, cy = SIZE // 2, SIZE // 2
r = 108
diamond = [(cx, cy - r), (cx + r, cy), (cx, cy + r), (cx - r, cy)]
draw.polygon(diamond, fill=(124, 92, 255, 255))
r2 = 66
inner_d = [(cx, cy - r2), (cx + r2, cy), (cx, cy + r2), (cx - r2, cy)]
draw.polygon(inner_d, fill=(241, 245, 249, 255))
r3 = 30
core_d = [(cx, cy - r3), (cx + r3, cy), (cx, cy + r3), (cx - r3, cy)]
draw.polygon(core_d, fill=(11, 15, 28, 255))

img.save(OUT, format="ICO", sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)])
print("Saved", OUT)
