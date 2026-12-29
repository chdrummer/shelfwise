"""Made-up movie posters for demo mode and the screenshots on GitHub. All drawn here, so nothing in them
belongs to a studio. The adjective in a title picks the colours and the noun picks the scene."""
from __future__ import annotations

import hashlib
import math
import random

from PIL import Image, ImageChops, ImageDraw, ImageFilter

from . import posters

W, H = 800, 1200  # drawn at twice the size, then scaled down

# sky top, sky bottom, far shapes, near shapes, light, title
P = {
    "Silent": ("#12303c", "#7fb6b8", "#3f7480", "#0b1a21", "#f0f3e4", "#f7f5ea"),
    "Crimson": ("#3a060b", "#d8352b", "#7d1519", "#1a0508", "#ffbd8a", "#fff0e0"),
    "Last": ("#2a2440", "#f0a25c", "#8a5055", "#17122a", "#ffe0a0", "#fff3dc"),
    "Midnight": ("#050b26", "#2b57a8", "#152f6b", "#030617", "#f4efc4", "#f2f5fb"),
    "Broken": ("#322a26", "#d1a074", "#80604c", "#1a1311", "#ffdca8", "#fbf1e2"),
    "Golden": ("#5c2c05", "#ffc043", "#b0660f", "#2a1306", "#fff3b0", "#fff6d8"),
    "Hidden": ("#04271f", "#4fa370", "#1d5a40", "#04140f", "#eef2a8", "#f3f6dc"),
    "Electric": ("#0a0f3a", "#2f7de0", "#19378a", "#060824", "#9ff0ff", "#eefaff"),
    "Lost": ("#17474a", "#efc27a", "#7c8a5d", "#0f2626", "#fff0bf", "#fdf6e2"),
    "Savage": ("#2b1108", "#ec6f22", "#8c3a12", "#170a05", "#ffcf7a", "#fff0d6"),
    "Frozen": ("#2f79a8", "#dff3fa", "#7fb8d4", "#123450", "#ffffff", "#ffffff"),
    "Burning": ("#240704", "#ff6417", "#992c0a", "#160504", "#ffdc72", "#fff3da"),
    "Distant": ("#37538f", "#f7b9a0", "#8f7aa6", "#1b2347", "#fff0cf", "#fff6ec"),
    "Iron": ("#14202b", "#7ea3b8", "#3d5c70", "#0a1219", "#e6f1f2", "#f2f6f6"),
    "Velvet": ("#2a0626", "#b5306a", "#64174a", "#170414", "#ffc39a", "#ffece0"),
    "Wild": ("#1c4a1e", "#f0c13c", "#6e8a24", "#10240f", "#fff2a0", "#fdf6d8"),
    "Hollow": ("#14181c", "#9a948a", "#4b4a48", "#0a0b0d", "#efe6d2", "#f4eee2"),
    "Neon": ("#120532", "#c02a8c", "#4a1a7c", "#0b0420", "#ff9fc0", "#fff0f7"),
    "Quiet": ("#5fa6b4", "#fde8c4", "#a5c0ac", "#234852", "#fffbe8", "#fffcf2"),
    "Endless": ("#0f3f73", "#ffa268", "#6a6a94", "#0c1f3c", "#ffe6ae", "#fff4e0"),
    "Paper": ("#ecdcbc", "#fbf3e0", "#d8a35c", "#4a2a20", "#d8452c", "#2e2822"),
    "Glass": ("#0f5f6a", "#a6e0d2", "#4b9c9c", "#0a2c34", "#fbfde4", "#f8fdf8"),
    "Northern": ("#062436", "#2fb08c", "#125a5c", "#04121c", "#c8ffd8", "#edfbf2"),
    "Lucky": ("#0f5560", "#ffc857", "#5f9a5c", "#0d2a30", "#fff4bc", "#fff8e2"),
}
TAGLINES = ["Some doors stay open.", "Nobody leaves the same.", "It was never about the money.", "Listen closely.",
            "One night. One way out.", "Every road ends somewhere.", "The past keeps its own time.",
            "Home is further than you think.", "Trust the quiet ones.", "What was buried is waking."]


def _c(h):
    return tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))


def _mix(a, b, t):
    return tuple(int(x + (y - x) * t) for x, y in zip(a, b))


class Scene:
    def __init__(self, title: str, year, cast: list):
        words = [w for w in title.split() if w != "The"]
        self.title, self.year, self.cast = title, year, cast
        self.r = random.Random(int(hashlib.md5(title.encode()).hexdigest()[:8], 16))
        self.top, self.low, self.far, self.near, self.light, self.ink = map(_c, P.get(words[0], P["Silent"]))
        self.img = posters.gradient(W, H, self.top, self.low)
        self.noun = words[-1]

    @property
    def d(self):
        return ImageDraw.Draw(self.img)

    # -- building blocks
    def glow(self, x, y, r, strength=.8, color=None):
        m = Image.new("L", (W // 4, H // 4), 0)
        ImageDraw.Draw(m).ellipse([(x - r) / 4, (y - r) / 4, (x + r) / 4, (y + r) / 4], fill=int(255 * strength))
        m = m.filter(ImageFilter.GaussianBlur(r / 9)).resize((W, H))
        self.img.paste(Image.new("RGB", (W, H), color or self.light), (0, 0), m)

    def sun(self, x, y, r, color=None):
        self.glow(x, y, r * 2.1, .32)
        self.d.ellipse([x - r, y - r, x + r, y + r], fill=color or _mix(self.light, self.low, .12))

    def stars(self, n=130, down=.55):
        d = self.d
        for _ in range(n):
            x, y, s = self.r.random() * W, self.r.random() ** 1.4 * H * down, self.r.choice([1, 1, 1.5, 2.4])
            d.ellipse([x - s, y - s, x + s, y + s], fill=_mix(self.light, self.top, self.r.random() * .6))

    def hills(self, y, rough, color, step=16, sharp=False):
        pts, a, b, c = [], *(self.r.random() * 6.3 for _ in range(3))
        for x in range(0, W + step, step):
            v = math.sin(x / 190 + a) * .55 + math.sin(x / 83 + b) * .28 + math.sin(x / 37 + c) * .12
            if sharp:
                v = abs(math.sin(x / 150 + a)) * 1.2 + abs(math.sin(x / 61 + b)) * .5 - 1 + self.r.random() * .1
            pts.append((x, y - v * rough))
        self.d.polygon([(0, H), *pts, (W, H)], fill=color)

    def haze(self, y, h, t=.5, color=None):
        m = Image.new("L", (1, H), 0)
        px = m.load()
        for i in range(H):
            px[0, i] = int(255 * t * max(0, 1 - abs(i - y) / h))
        self.img.paste(Image.new("RGB", (W, H), color or self.low), (0, 0), m.resize((W, H)))

    def person(self, x, y, h, color=None):
        """Someone standing with their back to us; y is where their feet are."""
        d, c, w = self.d, color or self.near, h * .115
        d.ellipse([x - h * .062, y - h, x + h * .062, y - h * .855], fill=c)
        d.rectangle([x - h * .025, y - h * .88, x + h * .025, y - h * .8], fill=c)
        d.polygon([(x - w * .9, y - h * .79), (x - w * .3, y - h * .83), (x + w * .3, y - h * .83), (x + w * .9, y - h * .79),
                   (x + w * 1.25, y - h * .4), (x + w * 1.05, y - h * .3), (x - w * 1.05, y - h * .3), (x - w * 1.25, y - h * .4)], fill=c)
        d.polygon([(x - w * .95, y - h * .34), (x - w * .08, y - h * .34), (x - w * .22, y), (x - w * .85, y)], fill=c)
        d.polygon([(x + w * .08, y - h * .34), (x + w * .95, y - h * .34), (x + w * .8, y), (x + w * .2, y)], fill=c)

    def pines(self, y, h, color, n=26):
        d = self.d
        for _ in range(n):
            x, s = self.r.random() * (W + 80) - 40, h * (.55 + self.r.random() * .6)
            base = y + self.r.random() * 40
            for k in range(6):
                t = k / 6
                w = s * (.07 + .17 * t)
                d.polygon([(x, base - s * (1 - t * .85)), (x - w, base - s * (.74 - t * .74)), (x + w, base - s * (.74 - t * .74))], fill=color)
        d.rectangle([0, y + 20, W, H], fill=color)

    def skyline(self, y, tall, color, lit=0.0):
        d, x = self.d, -20
        while x < W:
            w, h = self.r.randint(44, 104), tall * (.35 + self.r.random() ** 1.6 * .75)
            d.rectangle([x, y - h, x + w, H], fill=color)
            if self.r.random() < .3:
                d.rectangle([x + w / 2 - 3, y - h - 60, x + w / 2 + 3, y - h], fill=color)
            for wy in range(int(y - h) + 18, H, 26):
                for wx in range(int(x) + 10, int(x + w) - 12, 20):
                    if self.r.random() < lit:
                        d.rectangle([wx, wy, wx + 8, wy + 12], fill=_mix(self.light, color, .2 + self.r.random() * .5))
            x += w + self.r.randint(-4, 10)

    def water(self, y, x=None, shine=True):
        self.img.paste(posters.gradient(W, H - y, _mix(self.low, self.far, .55), self.near), (0, y))
        d = self.d
        for i in range(90 if shine else 0):
            t = self.r.random() ** 1.5
            yy, w = y + t * (H - y) * .8, (12 + 95 * t) * self.r.random()
            cx = (x or W / 2) + self.r.gauss(0, 26 + 80 * t)
            d.line([cx - w, yy, cx + w, yy], fill=_mix(self.light, self.near, .15 + t * .75), width=2 + int(4 * t))

    # -- scenes
    def draw(self):
        getattr(self, "s_" + {
            "Horizon": "sea", "Harbor": "harbor", "Empire": "city", "Garden": "tree", "Signal": "tower", "Kingdom": "castle",
            "Road": "road", "River": "river", "Witness": "window", "Machine": "machine", "Summer": "palms",
            "Frontier": "desert", "Echo": "rings", "Circus": "circus", "Orchard": "tree", "Station": "space",
            "Mirror": "mirror", "Heist": "city", "Tide": "wave", "Protocol": "corridor", "Lantern": "forest",
            "Canyon": "canyon", "Parade": "balloons", "Saint": "arch"}.get(self.noun, "sea"))()
        return self.finish()

    def s_sea(self):
        x = self.r.randint(280, 520)
        self.sun(x, 560, 120)
        self.water(650, x)
        self.hills(1010, 26, self.near)

    def s_harbor(self):
        self.sun(560, 380, 70)
        self.haze(640, 200, .5)
        self.hills(640, 50, self.far)
        self.water(660, 560)
        d = self.d
        d.polygon([(150, 700), (178, 360), (232, 360), (262, 700)], fill=self.near)
        d.rectangle([168, 322, 242, 362], fill=self.near)
        d.rectangle([182, 292, 228, 326], fill=self.light)
        d.polygon([(170, 292), (205, 252), (240, 292)], fill=self.near)
        self.glow(205, 308, 90, .6)
        self.d.polygon([(0, 690), (330, 690), (420, 760), (0, 830)], fill=self.near)
        self.d.polygon([(500, 800), (700, 800), (672, 846), (526, 846)], fill=self.near)
        self.d.polygon([(596, 790), (596, 620), (690, 790)], fill=_mix(self.near, self.low, .35))

    def s_city(self):
        self.sun(self.r.randint(260, 540), 430, 150)
        self.skyline(760, 420, _mix(self.far, self.low, .35))
        self.haze(760, 240, .55)
        self.skyline(860, 380, self.far, .06)
        self.haze(900, 160, .3)
        self.skyline(900, 200, self.near, .16)
        if self.noun == "Heist":
            self.d.rectangle([0, 850, W, H], fill=self.near)
            for i, h in enumerate((230, 262, 214)):
                self.person(270 + i * 130, 856, h)

    def s_tree(self):
        self.sun(400, 470, 210)
        self.haze(800, 200, .45)
        self.hills(850, 40, self.far)
        self.hills(910, 46, self.near)
        stack = [(400, 900, -math.pi / 2, 210, 30)]
        d = self.d
        while stack:
            x, y, a, l, w = stack.pop()
            x2, y2 = x + math.cos(a) * l, y + math.sin(a) * l
            d.line([x, y, x2, y2], fill=self.near, width=max(2, int(w)))
            if l > 26:
                for s in (-1, 1):
                    stack.append((x2, y2, a + s * (.32 + self.r.random() * .3), l * (.68 + self.r.random() * .14), w * .66))
            elif self.noun == "Garden" or self.r.random() < .5:
                s = 5 + self.r.random() * 11
                d.ellipse([x2 - s, y2 - s, x2 + s, y2 + s], fill=_mix(self.near, self.light if self.noun == "Garden" else self.far, .3 + self.r.random() * .5))

    def s_tower(self):
        self.stars()
        self.glow(400, 250, 260, .28)
        for k in range(5):
            r = 90 + k * 75
            self.d.arc([400 - r, 250 - r, 400 + r, 250 + r], 200, 340, fill=_mix(self.light, self.top, .3 + k * .14), width=5)
        self.haze(840, 260, .6)
        self.hills(880, 60, self.far)
        self.hills(960, 50, self.near)
        d, c = self.d, self.near
        for s in (-1, 1):
            d.line([400 + s * 12, 260, 400 + s * 105, 960], fill=c, width=11)
        for k in range(11):
            y, y2 = 300 + k * 62, 362 + k * 62
            w, w2 = 12 + (y - 260) * .133, 12 + (y2 - 260) * .133
            d.line([400 - w, y, 400 + w, y], fill=c, width=5)
            d.line([400 - w, y, 400 + w2, y2], fill=c, width=4)
            d.line([400 + w, y, 400 - w2, y2], fill=c, width=4)
        d.line([400, 170, 400, 270], fill=c, width=8)
        self.glow(400, 168, 40, 1)

    def s_castle(self):
        self.sun(530, 400, 120)
        self.hills(700, 130, _mix(self.far, self.low, .4), sharp=True)
        self.haze(720, 230, .6)
        self.hills(850, 80, self.far)
        d, c = self.d, self.near
        for x, w, h in ((300, 74, 330), (410, 90, 430), (500, 60, 260), (230, 50, 210)):
            d.rectangle([x - w / 2, 860 - h, x + w / 2, 920], fill=c)
            d.polygon([(x - w * .66, 860 - h), (x, 860 - h - w * 1.7), (x + w * .66, 860 - h)], fill=c)
            d.rectangle([x - 6, 900 - h, x + 6, 930 - h], fill=self.light)
        d.rectangle([225, 740, 520, 940], fill=c)
        self.hills(940, 60, c)

    def s_road(self):
        self.sun(400, 610, 110)
        self.hills(640, 70, _mix(self.far, self.low, .3), sharp=True)
        self.haze(650, 170, .5)
        self.img.paste(posters.gradient(W, H - 650, self.far, self.near), (0, 650))
        d = self.d
        d.polygon([(388, 650), (412, 650), (860, H), (-60, H)], fill=_mix(self.near, self.far, .16))
        for k in range(9):
            t, t2 = (k / 9) ** 2, ((k + .5) / 9) ** 2
            y, y2 = 655 + t * 545, 655 + t2 * 545
            d.polygon([(400 - 1 - t * 12, y), (400 + 1 + t * 12, y), (400 + 1 + t2 * 12, y2), (400 - 1 - t2 * 12, y2)], fill=self.light)
        for k in range(6):
            t = (k / 6) ** 1.8
            x, y, h = 440 + t * 420, 660 + t * 330, 40 + t * 460
            d.line([x, y, x, y - h], fill=self.near, width=3 + int(9 * t))
            d.line([x - h * .16, y - h * .9, x + h * .16, y - h * .9], fill=self.near, width=2 + int(7 * t))

    def s_river(self):
        self.sun(270, 440, 70)
        self.hills(600, 190, _mix(self.far, self.low, .45), sharp=True)
        self.haze(640, 220, .5)
        self.hills(700, 130, self.far, sharp=True)
        self.d.rectangle([0, 760, W, H], fill=self.near)
        left, right = [], []
        for k in range(41):
            t = k / 40
            cx, w = 420 + math.sin(t * 7) * (30 + 150 * t), 8 + 210 * t ** 1.7
            left.append((cx - w, 760 + t * 440))
            right.append((cx + w, 760 + t * 440))
        self.d.polygon(left + right[::-1], fill=_mix(self.low, self.far, .2))
        self.pines(775, 110, _mix(self.near, self.far, .2), 0)
        d = self.d
        d.polygon(left + right[::-1], fill=_mix(self.low, self.far, .2))
        for s in (0, 1):
            for _ in range(9):
                x, h = (self.r.random() * 250) if s else W - self.r.random() * 250, 150 + self.r.random() * 170
                y = 860 + self.r.random() * 130
                for k in range(6):
                    t = k / 6
                    d.polygon([(x, y - h * (1 - t * .85)), (x - h * (.06 + .15 * t), y - h * (.74 - t * .74)), (x + h * (.06 + .15 * t), y - h * (.74 - t * .74))], fill=self.near)

    def s_window(self):
        self.img.paste(self.near, (0, 0, W, H))
        self.img.paste(posters.gradient(480, 700, self.low, self.far), (160, 200))
        self.skyline_in(160, 200, 480, 700)
        d = self.d
        for y in range(200, 900, 34):
            d.rectangle([160, y, 640, y + 13], fill=self.near)
        self.glow(400, 480, 250, .22)
        self.person(400, 1130, 720)

    def skyline_in(self, x, y, w, h):
        d, i = self.d, x
        while i < x + w - 10:
            bw = min(self.r.randint(40, 80), x + w - i)
            d.rectangle([i, y + h - h * (.2 + self.r.random() * .4), i + bw, y + h], fill=_mix(self.far, self.near, .4))
            i += bw

    def s_machine(self):
        self.glow(400, 480, 330, .3)
        d = self.d
        for x, y, r, n, c in ((400, 480, 270, 22, self.far), (610, 700, 130, 13, self.near), (215, 730, 165, 15, self.near)):
            pts = []
            for k in range(n * 4):
                a, rr = k / (n * 4) * math.tau, r if k % 4 < 2 else r * .87
                pts.append((x + math.cos(a) * rr, y + math.sin(a) * rr))
            d.polygon(pts, fill=c)
            hole = _mix(self.low, self.top, .35)
            d.ellipse([x - r * .62, y - r * .62, x + r * .62, y + r * .62], fill=hole)
            for k in range(5):
                a = k / 5 * math.tau + .3
                d.line([x, y, x + math.cos(a) * r * .7, y + math.sin(a) * r * .7], fill=c, width=int(r * .14))
            d.ellipse([x - r * .2, y - r * .2, x + r * .2, y + r * .2], fill=c)

    def s_palms(self):
        self.sun(400, 560, 190)
        self.water(690, 400)
        self.hills(960, 34, self.near)
        d = self.d
        for x, h, lean in ((140, 640, 70), (660, 520, -60), (735, 700, -40)):
            pts = [(x + lean * (t / 12) ** 2, 990 - h * t / 12) for t in range(13)]
            d.line(pts, fill=self.near, width=16, joint="curve")
            cx, cy = pts[-1]
            for k in range(9):
                a = -math.pi + k / 8 * math.pi + self.r.random() * .2
                leaf = [(cx + math.cos(a) * 165 * t / 8, cy + math.sin(a) * 80 * t / 8 + (t / 8) ** 2 * 110) for t in range(9)]
                d.polygon(leaf + [(px, py + 20 * math.sin(i / 8 * math.pi)) for i, (px, py) in reversed(list(enumerate(leaf)))], fill=self.near)

    def s_desert(self):
        self.sun(560, 520, 100)
        d = self.d
        for x, w, h, c in ((110, 250, 260, .5), (640, 330, 330, .4), (380, 130, 200, .55)):
            c = _mix(self.far, self.low, c)
            d.polygon([(x - w * .6, 720), (x - w * .45, 720 - h), (x + w * .4, 720 - h * .96), (x + w * .6, 720)], fill=c)
        self.haze(700, 150, .45)
        self.hills(750, 26, self.far)
        self.hills(800, 40, self.near)
        self.person(300, 800, 170)
        self.person(366, 804, 132)

    def s_rings(self):
        d = self.d
        for k in range(13, 0, -1):
            r = k * 58
            d.ellipse([400 - r, 520 - r, 400 + r, 520 + r], fill=_mix(self.near, self.low, (13 - k) / 13) if k % 2 else _mix(self.top, self.far, (13 - k) / 13))
        self.glow(400, 520, 110, .85)
        self.person(400, 640, 230)

    def s_circus(self):
        self.stars(90, .5)
        self.glow(400, 640, 420, .3)
        d, cx = self.d, 400
        n, y0, y1, y2 = 10, 420, 690, 930
        for k in range(n):
            x, x2 = cx - 300 + k * 60, cx - 240 + k * 60
            c = self.light if k % 2 else _mix(self.far, self.near, .25)
            d.polygon([(cx, y0), (x, y1), (x2, y1)], fill=c)
            d.polygon([(x, y1), (x2, y1), (x2 * 1.0, y2), (x, y2)], fill=_mix(c, self.near, .28))
            d.pieslice([x, y1 - 26, x2, y1 + 34], 0, 180, fill=c)
        d.polygon([(cx - 70, y2), (cx, 730), (cx + 70, y2)], fill=self.near)
        d.line([cx, 350, cx, y0 + 6], fill=self.near, width=7)
        d.polygon([(cx, 350), (cx + 76, 372), (cx, 396)], fill=self.low)
        self.hills(940, 14, self.near)

    def s_space(self):
        self.stars(240, .95)
        x, y, r = 400, 520, 250
        planet = Image.new("L", (W, H), 0)
        ImageDraw.Draw(planet).ellipse([x - r, y - r, x + r, y + r], fill=255)
        self.glow(x - 60, y - 60, r * 1.35, .3, self.low)
        self.img.paste(posters.gradient(W, H, self.low, self.far), (0, 0), planet)
        shade = Image.new("L", (W, H), 0)
        ImageDraw.Draw(shade).ellipse([x - r + 110, y - r + 80, x + r + 190, y + r + 190], fill=235)
        self.img.paste(Image.new("RGB", (W, H), self.near), (0, 0), ImageChops.multiply(planet, shade.filter(ImageFilter.GaussianBlur(40))))
        ring = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        rd = ImageDraw.Draw(ring)
        for k in range(4):
            rd.ellipse([x - 390 + k * 17, y - 74 + k * 4, x + 390 - k * 17, y + 74 - k * 4], outline=(*_mix(self.light, self.low, k * .22), 230), width=7)
        ring = ring.rotate(18, center=(x, y))
        front = Image.new("L", (W, H), 0)
        ImageDraw.Draw(front).polygon([(0, y + 122), (W, y - 138), (W, H), (0, H)], fill=255)
        mask = ImageChops.multiply(ring.split()[3], ImageChops.lighter(front, ImageChops.invert(planet)))
        self.img.paste(ring.convert("RGB"), (0, 0), mask)
        self.hills(1000, 40, self.near)

    def s_mirror(self):
        self.sun(400, 470, 160)
        self.haze(640, 180, .4)
        self.hills(646, 40, self.far)
        self.person(400, 660, 330)
        half = self.img.crop((0, 60, W, 660)).transpose(Image.Transpose.FLIP_TOP_BOTTOM)
        self.img.paste(Image.blend(half, Image.new("RGB", half.size, self.near), .42), (0, 660))
        d = self.d
        for k in range(46):
            y = 668 + self.r.random() * 440
            w, x = 20 + self.r.random() * 150, self.r.random() * W
            d.line([x - w, y, x + w, y], fill=_mix(self.low, self.near, .3 + self.r.random() * .5), width=3)

    def s_wave(self):
        self.sun(570, 330, 90)
        for k in range(7):
            t = k / 6
            y, c = 560 + t * 420, _mix(_mix(self.far, self.low, .5), self.near, t)
            a = self.r.random() * 6
            pts = [(x, y - math.sin(x / (120 + 60 * t) + a) * (20 + 46 * t) - abs(math.sin(x / 260 + a)) * 60) for x in range(0, W + 10, 10)]
            self.d.polygon([(0, H), *pts, (W, H)], fill=c)
            self.d.line(pts, fill=_mix(c, self.light, .4), width=5)
            if k == 2:
                self.d.polygon([(250, 640), (390, 640), (368, 676), (272, 676)], fill=self.near)
                self.d.polygon([(316, 632), (316, 500), (388, 632)], fill=self.light)

    def s_corridor(self):
        self.img.paste(self.near, (0, 0, W, H))
        d = self.d
        for k in range(11):
            t = (1 - k / 11) ** 1.7
            w, h = 60 + 440 * t, 110 + 640 * t
            d.rectangle([400 - w, 560 - h, 400 + w, 560 + h * .9], outline=_mix(self.light, self.near, .25 + .65 * t), width=3 + int(9 * t), fill=_mix(self.low, self.near, .55 + .4 * t))
        self.glow(400, 560, 120, .9)
        self.person(400, 740, 270)

    def s_forest(self):
        self.glow(400, 560, 330, .4)
        self.pines(840, 560, _mix(self.far, self.low, .35), 16)
        self.haze(760, 330, .5)
        self.pines(930, 620, self.far, 11)
        self.haze(880, 200, .28)
        self.pines(800, 170, self.near, 18)
        self.person(400, 806, 210)
        self.glow(452, 706, 120, .75)
        self.d.rounded_rectangle([440, 690, 464, 724], 6, fill=self.light)

    def s_canyon(self):
        self.sun(400, 420, 105)
        d = self.d
        for k in range(5):
            t = k / 4
            c = _mix(_mix(self.far, self.low, .6), self.near, t)
            gap = 60 + 215 * t
            for s in (-1, 1):
                pts = [(400 + s * (gap + 500), 360 + 90 * t)]
                x = gap + 230
                for j in range(9):
                    pts.append((400 + s * (x + self.r.random() * 24), 360 + 90 * t + j * 85))
                    x -= 30 + self.r.random() * 14
                pts += [(400 + s * max(0, x), H), (400 + s * (gap + 500), H)]
                d.polygon(pts, fill=c)
        d.rectangle([0, 1010, W, H], fill=self.near)

    def s_balloons(self):
        self.sun(250, 330, 80)
        self.haze(840, 260, .45)
        self.hills(860, 60, self.far)
        self.hills(950, 40, self.near)
        d = self.d
        for x, y, r in ((470, 420, 150), (210, 610, 82), (650, 690, 60), (330, 250, 44)):
            for k in range(6, 0, -1):
                w = r * k / 6
                d.ellipse([x - w, y - r, x + w, y + r], fill=_mix(self.far, self.light, .15) if k % 2 else _mix(self.near, self.far, .4))
            d.polygon([(x - r * .62, y + r * .74), (x + r * .62, y + r * .74), (x + r * .16, y + r * 1.28), (x - r * .16, y + r * 1.28)], fill=_mix(self.near, self.far, .3))
            d.rectangle([x - r * .15, y + r * 1.36, x + r * .15, y + r * 1.58], fill=self.near)

    def s_arch(self):
        self.img.paste(self.near, (0, 0, W, H))
        m = Image.new("L", (W, H), 0)
        md = ImageDraw.Draw(m)
        md.pieslice([190, 150, 610, 570], 180, 360, fill=255)
        md.rectangle([190, 360, 610, 960], fill=255)
        inside = posters.gradient(W, H, _mix(self.light, self.low, .3), self.far)
        self.img.paste(inside, (0, 0), m)
        d = self.d
        for k in range(1, 4):
            d.line([190 + k * 105, 150, 190 + k * 105, 960], fill=self.near, width=9)
        for y in range(360, 960, 120):
            d.line([190, y, 610, y], fill=self.near, width=9)
        d.ellipse([318, 268, 482, 432], outline=self.near, width=12, fill=self.light)
        self.glow(400, 480, 300, .25)
        self.img.paste(self.near, (0, 960, W, H))
        self.person(400, 1040, 460)

    # -- lettering
    def finish(self):
        r, img = self.r, self.img
        paper = sum(self.top) > 450
        # darker edges and a dark foot for the title
        v = Image.new("L", (W // 8, H // 8), 0)
        ImageDraw.Draw(v).ellipse([-14, -20, W // 8 + 14, H // 8 + 20], fill=255)
        v = v.filter(ImageFilter.GaussianBlur(14)).resize((W, H))
        img.paste(Image.composite(img, Image.blend(img, Image.new("RGB", (W, H), self.near), .3), v))
        face = r.choice(["bold", "bold", "modern", "classic", "classic"])
        words = self.title if face == "classic" and r.random() < .5 else self.title.upper()
        top = r.random() < .5 and self.noun in ("Horizon", "Road", "Frontier")
        ink = self.ink
        if not (top and paper):
            foot = self.near
            m = posters.bottom_fade(W, H, .62 if not top else .8, 235)
            img.paste(Image.new("RGB", (W, H), foot), (0, 0), m)
            if paper:
                ink = _c("#f3ead8")
        lines, size = self.fit(words, face)
        f, gap = posters.font(face, size), size * (1.06 if face == "bold" else 1.08)
        y = 96 if top else 1066 - gap * len(lines)
        self.text(lines, f, gap, y, ink, spread=face != "bold" and size * .06)
        small = posters.font("modern", 23)
        self.text(["     ".join(n.upper() for n in self.cast[:3])], small, 0, 44 if not top else 1010, _mix(ink, self.near, .12), 4)
        if top:
            self.text([r.choice(TAGLINES)], posters.font("classic", 29), 0, y + gap * len(lines) + 22, _mix(self.light, ink, .3), 1)
        credits = posters.font("bold", 19)
        self.text([f"A {self.cast[0].split()[-1]} & {self.cast[1].split()[-1]} PICTURE   {self.cast[2]}   MUSIC BY {self.cast[1]}".upper(),
                   f"WRITTEN BY {self.cast[0]}   PRODUCED BY {self.cast[2]}   {self.year}".upper()], credits, 27, 1104, _mix(ink, self.near, .42), 2)
        out = self.img.resize((W // 2, H // 2), Image.Resampling.LANCZOS)
        # film grain, the same every time: a poster that looks new would be uploaded again
        noise = Image.frombytes("L", out.size, r.randbytes(out.width * out.height))
        return Image.blend(out, Image.merge("RGB", (noise,) * 3), .035)

    def fit(self, text, face):
        words = text.split()
        best = ([text], 40)
        layouts = [[" ".join(words)], [" ".join(words[:-1]), words[-1]]] + ([words] if len(words) == 3 and self.r.random() < .3 else [])
        for lines in layouts:
            for size in range(210, 40, -4):
                f = posters.font(face, size)
                sp = 0 if face == "bold" else size * .06
                if max(f.getlength(x) + sp * len(x) for x in lines) <= 680 and size * 1.08 * len(lines) <= 300:
                    if size > best[1]:
                        best = (lines, size)
                    break
        return best

    def text(self, lines, f, gap, y, color, spread=0):
        d = self.d
        for i, line in enumerate(lines):
            w = sum(f.getlength(ch) + spread for ch in line) - spread if spread else f.getlength(line)
            x = (W - w) / 2
            if not spread:
                d.text((x, y + i * gap), line, font=f, fill=color)
                continue
            for ch in line:
                d.text((x, y + i * gap), ch, font=f, fill=color)
                x += f.getlength(ch) + spread


def draw(title: str, year, cast: list) -> Image.Image:
    return Scene(title, year, cast or ["Ava Stone", "Marcus Lee", "Lena Ortiz"]).draw()
