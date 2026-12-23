"""Draws the ten product photos of the Medusa benchmark app (ADR-0020), under the
file names upstream's seed uses. Every shape and color is made up here: nothing is
traced or taken from the starter's own photos, which carry no license.

Run from the repository root: uv run python bench/apps/medusa/media/draw.py
"""

from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

WIDTH, HEIGHT = 839, 1049  # upstream's photos are 1678 x 2098, the same shape
SCALE = 2  # drawn larger, then scaled down, for smooth edges
CENTER = WIDTH / 2
BACKDROP = ((236, 236, 239), (214, 215, 221))

# Half outlines, from the neck or waist to the bottom middle. A point is (distance
# from the center line, height); a pair of points is a curve's control and its end.
TEE = [(78, 232), (205, 282), ((262, 312), (322, 470)), (232, 520), (186, 440)]
TEE += [((178, 640), (190, 868)), ((90, 882), (0, 882))]
SWEATSHIRT = [(80, 214), (206, 262), ((262, 296), (300, 560)), (330, 838), (258, 852)]
SWEATSHIRT += [((226, 620), (190, 470)), ((186, 660), (196, 880)), ((90, 892), (0, 892))]
SWEATPANTS = [(150, 150), ((186, 330), (196, 560)), ((196, 760), (164, 958))]
SWEATPANTS += [(72, 958), ((60, 700), (22, 424)), (0, 404)]
SHORTS = [(176, 262), ((226, 430), (268, 742)), ((150, 770), (52, 762))]
SHORTS += [((40, 640), (16, 566)), (0, 548)]

BLACK, WHITE = (43, 44, 49), (249, 249, 247)
FADED_GREEN, FADED_RUST, GRAY = (131, 148, 128), (178, 116, 92), (150, 153, 160)


def shade(color, amount):
    """`color` moved toward white (positive) or black (negative)."""
    target = 255 if amount > 0 else 0
    return tuple(round(c + (target - c) * abs(amount)) for c in color)


def curve(start, control, end, steps=40):
    for i in range(1, steps + 1):
        t = i / steps
        a, b, c = (1 - t) ** 2, 2 * t * (1 - t), t * t
        yield tuple(a * s + b * m + c * e for s, m, e in zip(start, control, end))


def path(points):
    """The points of a half outline, with its curves worked out."""
    out = []
    for point in points:
        if isinstance(point[0], tuple):
            out += curve(out[-1], *point)
        else:
            out.append(point)
    return out


class Photo:
    """One garment on a plain backdrop, in coordinates of the finished photo."""

    def __init__(self, half, color, neck=0):
        self.size = (WIDTH * SCALE, HEIGHT * SCALE)
        self.color = color
        self.edge = shade(color, 0.28 if sum(color) < 200 else -0.24)
        right = path(half)
        top = right[0]
        # The neckline (or waistband) dips by `neck` at the center line.
        opening = list(curve((-top[0], top[1]), (0, top[1] + 2 * neck), top))
        left = [(-x, y) for x, y in reversed(right)]
        self.outline = opening + right + left
        self.mask = Image.new("L", self.size, 0)
        ImageDraw.Draw(self.mask).polygon(self._pixels(self.outline), fill=255)
        self.image = self._backdrop()
        self._shadow()
        self.image.paste(Image.new("RGB", self.size, color), mask=self.mask)

    def _pixels(self, points):
        return [((CENTER + x) * SCALE, y * SCALE) for x, y in points]

    def _backdrop(self):
        light = Image.linear_gradient("L").resize(self.size)
        top, bottom = (Image.new("RGB", self.size, c) for c in BACKDROP)
        return Image.composite(bottom, top, light)

    def _shadow(self):
        soft = ImageChops.offset(self.mask, 0, 16 * SCALE)
        soft = soft.filter(ImageFilter.GaussianBlur(20 * SCALE)).point(lambda v: v // 3)
        self.image.paste(Image.new("RGB", self.size, (60, 62, 72)), mask=soft)

    def fold(self, points, width, amount):
        """A soft light or dark band across the cloth, on both sides."""
        band = Image.new("L", self.size, 0)
        draw = ImageDraw.Draw(band)
        for side in (1, -1):
            line = self._pixels([(side * x, y) for x, y in path(points)])
            draw.line(line, fill=150, width=width * SCALE, joint="curve")
        band = band.filter(ImageFilter.GaussianBlur(width * SCALE * 0.6))
        tone = Image.new("RGB", self.size, shade(self.color, amount))
        self.image.paste(tone, mask=ImageChops.multiply(band, self.mask))

    def seam(self, points, width=3, mirror=True):
        """A stitched line, kept on the cloth; a mirrored one is on both sides."""
        thread = Image.new("L", self.size, 0)
        draw = ImageDraw.Draw(thread)
        for side in (1, -1) if mirror else (1,):
            line = self._pixels([(side * x, y) for x, y in path(points)])
            draw.line(line, fill=255, width=width * SCALE, joint="curve")
        tone = Image.new("RGB", self.size, self.edge)
        self.image.paste(tone, mask=ImageChops.multiply(thread, self.mask))

    def rib(self, corners):
        """A ribbed cuff, hem or waistband inside four corners, on both sides."""
        (x0, y0), (x1, y1), (x2, y2), (x3, y3) = corners
        self.seam([(x0, y0), (x1, y1)])
        for i in range(1, 12):
            t = i / 12
            top = (x0 + (x1 - x0) * t, y0 + (y1 - y0) * t)
            self.seam([top, (x3 + (x2 - x3) * t, y3 + (y2 - y3) * t)], width=1)

    def save(self, name):
        self.seam(self.outline + self.outline[:1], width=4, mirror=False)
        photo = self.image.resize((WIDTH, HEIGHT), Image.Resampling.LANCZOS)
        photo.save(Path(__file__).parent / name, optimize=True)


def tee(color, back):
    photo = Photo(TEE, color, neck=20 if back else 62)
    photo.fold([(150, 470), ((120, 660), (150, 850))], 26, -0.22)
    photo.fold([(60, 420), ((84, 600), (56, 820))], 18, 0.12)
    dip = 20 if back else 62
    photo.seam([(0, 232 + dip + 24), ((66, 232 + dip + 18), (96, 240))])
    photo.seam([(205, 282), ((178, 350), (186, 440))])
    photo.seam([(236, 502), (312, 454)], width=2)
    photo.seam([(0, 862), ((90, 862), (189, 848))], width=2)
    if back:
        photo.seam([(0, 330), ((110, 330), (196, 312))], width=2)
    else:
        pocket = [(58, 392), (142, 392), (142, 474), (100, 500), (58, 474), (58, 392)]
        photo.seam(pocket, mirror=False)
    return photo


def sweatshirt(color, back):
    photo = Photo(SWEATSHIRT, color, neck=16 if back else 46)
    photo.fold([(146, 480), ((116, 660), (150, 820))], 28, -0.2)
    photo.fold([(262, 420), ((284, 600), (296, 780))], 16, -0.18)
    photo.fold([(56, 400), ((80, 560), (52, 760))], 20, 0.14)
    dip = 16 if back else 46
    photo.seam([(0, 214 + dip + 30), ((70, 214 + dip + 24), (106, 226))])
    photo.seam([(206, 262), ((176, 360), (190, 470))])
    photo.rib([(0, 826), (194, 814), (196, 880), (0, 892)])
    photo.rib([(250, 800), (326, 788), (330, 838), (258, 852)])
    if back:
        photo.seam([(0, 322), ((110, 322), (194, 302))], width=2)
    else:
        photo.seam([(0, 330), (30, 292)], width=2)
        photo.seam([(0, 640), (104, 640), (150, 740), (150, 822)])
    return photo


def bottoms(half, color, back, waist, pocket, fold, hem):
    photo = Photo(half, color, neck=4 if back else 10)
    photo.fold(fold, 24, -0.2)
    photo.fold([(x * 0.62, y) for x, y in path(fold)], 16, 0.12)
    (x0, y0), (x1, y1) = waist
    photo.rib([(0, y1 + 8), (x1, y1), (x0, y0), (0, y0 + 6)])
    photo.rib(hem)
    crotch = half[-1][1]
    photo.seam([(0, y1 + 8), (0, crotch)], mirror=False)
    if back:
        x, y = pocket[0][0] - 92, y1 + 52
        patch = [(x, y), (x + 82, y), (x + 82, y + 84), (x + 41, y + 104)]
        photo.seam([*patch, (x, y + 84), (x, y)], mirror=False)
    else:
        photo.seam(pocket)
        photo.seam([(9, y0 + 26), ((26, y1 + 40), (15, y1 + 104))], width=4)
    return photo


def sweatpants(color, back):
    fold = [(118, 260), ((150, 560), (120, 900))]
    pocket = [(120, 208), ((132, 290), (182, 330))]
    hem = [(76, 912), (170, 912), (164, 958), (72, 958)]
    return bottoms(SWEATPANTS, color, back, ((150, 150), (158, 196)), pocket, fold, hem)


def shorts(color, back):
    fold = [(140, 360), ((186, 540), (166, 730))]
    pocket = [(142, 320), ((156, 400), (214, 440))]
    hem = [(50, 734), (264, 716), (268, 742), (52, 762)]
    return bottoms(SHORTS, color, back, ((176, 262), (186, 308)), pocket, fold, hem)


if __name__ == "__main__":
    for side in ("front", "back"):
        back = side == "back"
        tee(BLACK, back).save(f"tee-black-{side}.png")
        tee(WHITE, back).save(f"tee-white-{side}.png")
        sweatshirt(FADED_GREEN, back).save(f"sweatshirt-vintage-{side}.png")
        sweatpants(GRAY, back).save(f"sweatpants-gray-{side}.png")
        shorts(FADED_RUST, back).save(f"shorts-vintage-{side}.png")
