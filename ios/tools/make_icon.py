# Draws Pocket Garage's own 1024x1024 app icon (a jeans-pocket outline holding a roll-up door). Original artwork.
import sys
from PIL import Image, ImageDraw, ImageFilter
S = 1024
img = Image.new('RGB', (S, S))
px = img.load()
top, bot = (34, 18, 74), (232, 64, 120)
for y in range(S):
    t = y / (S - 1)
    c = tuple(int(top[i] + (bot[i] - top[i]) * t) for i in range(3))
    for x in range(S):
        px[x, y] = c
d = ImageDraw.Draw(img)
# pocket body
pocket = [(212, 250), (812, 250), (812, 640), (512, 860), (212, 640)]
shadow = Image.new('L', (S, S), 0)
ImageDraw.Draw(shadow).polygon([(x + 14, y + 22) for x, y in pocket], fill=150)
shadow = shadow.filter(ImageFilter.GaussianBlur(24))
img.paste((10, 6, 30), (0, 0), shadow)
d.polygon(pocket, fill=(250, 240, 230))
# stitching
inset = [(244, 282), (780, 282), (780, 622), (512, 818), (244, 622)]
for i in range(len(inset)):
    a, b = inset[i], inset[(i + 1) % len(inset)]
    n = 22
    for k in range(n):
        if k % 2: continue
        p = (a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n)
        q = (a[0] + (b[0] - a[0]) * (k + 1) / n, a[1] + (b[1] - a[1]) * (k + 1) / n)
        d.line([p, q], fill=(232, 64, 120), width=10)
# roll-up door inside the pocket
d.rounded_rectangle([352, 350, 672, 650], radius=22, fill=(34, 18, 74))
for i, y in enumerate(range(378, 630, 42)):
    d.rounded_rectangle([376, y, 648, y + 26], radius=8, fill=(255, 196, 64) if i == 0 else (88, 60, 160))
img.save(sys.argv[1])
