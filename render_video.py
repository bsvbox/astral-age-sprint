#!/usr/bin/env python3
"""Astral Age Sprint — procedural pilot video renderer.

Renders a 30-second vertical (720x1280, 24 fps) 80s New Age space magic
fantasy pilot, fully procedural: nebula sky, chrome geometry, glowing sigil,
synth pad — and one hooded traveller who appears in shot 1 and returns in
the last shot (same cloak, staff and sigil throughout).

Deterministic: fixed seed, no network, no randomness outside the seeded RNG.
Frames are piped raw to ffmpeg; audio is a generative synth pad written as
WAV, then muxed into video.mp4 (H.264 + AAC).

Usage: python3 render_video.py [--out-dir DIR] [--seconds 30]
"""
import argparse
import math
import os
import subprocess
import sys
import wave

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

SEED = 7
W, H = 720, 1280
FPS = 24
SECONDS = 30
NFRAMES = FPS * SECONDS
FONT_PATH = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"

# Palette: 80s New Age space magic — deep indigo, magenta, cyan, amber.
INK = (8, 6, 24)
CYAN = (90, 230, 255)
MAGENTA = (255, 90, 200)
AMBER = (255, 190, 90)
VIOLET = (150, 90, 255)


def make_rng():
    return np.random.default_rng(SEED)


def nebula_base(rng):
    """Precompute a soft nebula backdrop: dark indigo base + gaussian blobs."""
    small_w, small_h = 180, 320
    yy, xx = np.mgrid[0:small_h, 0:small_w].astype(np.float32)
    base = np.zeros((small_h, small_w, 3), np.float32)
    base[:, :] = (6, 5, 22)
    blobs = [
        # (cx, cy, sigma, color)
        (0.30, 0.25, 0.28, (150, 60, 170)),
        (0.72, 0.30, 0.24, (40, 90, 190)),
        (0.55, 0.55, 0.30, (120, 40, 150)),
        (0.20, 0.70, 0.26, (30, 120, 170)),
        (0.80, 0.75, 0.28, (170, 60, 120)),
        (0.50, 0.12, 0.20, (90, 50, 200)),
        (0.45, 0.90, 0.30, (60, 30, 130)),
    ]
    for cx, cy, sig, col in blobs:
        g = np.exp(-(((xx / small_w - cx) ** 2 + (yy / small_h - cy) ** 2)
                     / (2 * sig * sig)))
        for c in range(3):
            base[:, :, c] += g * col[c] * 0.42
    # Vertical falloff: darker at the bottom, brighter band near the top third.
    band = np.exp(-((yy / small_h - 0.30) ** 2) / (2 * 0.22 ** 2))
    base[:, :, 0] += band * 10
    base[:, :, 1] += band * 5
    base[:, :, 2] += band * 18
    img = Image.fromarray(np.clip(base, 0, 255).astype(np.uint8), "RGB")
    return img.resize((W, H), Image.BICUBIC)


def make_stars(rng, n=420):
    """Star positions, radii and base brightness (drawn per frame, twinkling)."""
    xs = rng.uniform(0, W, n)
    ys = rng.uniform(0, H * 0.92, n)
    r = rng.choice([1, 1, 1, 2, 2, 3], n)
    bright = rng.uniform(0.35, 1.0, n)
    speed = rng.uniform(0.6, 2.4, n)
    phase = rng.uniform(0, 2 * math.pi, n)
    warm = rng.random(n) < 0.25
    return xs, ys, r, bright, speed, phase, warm


def draw_stars(draw, stars, t):
    xs, ys, r, bright, speed, phase, warm = stars
    tw = 0.65 + 0.35 * np.sin(2 * math.pi * speed * t + phase)
    for x, y, rr, b, twk, w in zip(xs, ys, r, bright, tw, warm):
        # Stars stay bright: never darker than the sky behind them.
        v = int(150 + 105 * min(1.0, b * twk))
        col = (255, 225, 180) if w else (220, 235, 255)
        draw.ellipse([x - rr, y - rr, x + rr, y + rr],
                     fill=(int(col[0] * v / 255), int(col[1] * v / 255),
                           int(col[2] * v / 255)))


def glow_layer(size):
    """Transparent layer + draw handle, blurred and composited for glow."""
    layer = Image.new("RGBA", size, (0, 0, 0, 0))
    return layer, ImageDraw.Draw(layer)


def add_glow(img, layer, blur=12):
    soft = layer.filter(ImageFilter.GaussianBlur(blur))
    img.alpha_composite(soft)
    img.alpha_composite(layer)


def draw_sigil(draw, cx, cy, r, t, color=CYAN, alpha=255, lw=3):
    """Concentric glowing sigil: rings, radial ticks, inner triangle."""
    pulse = 1.0 + 0.05 * math.sin(2 * math.pi * 0.5 * t)
    r *= pulse
    for rr, w in ((r, lw), (r * 0.68, lw), (r * 0.42, 2)):
        draw.ellipse([cx - rr, cy - rr, cx + rr, cy + rr],
                     outline=color + (alpha,), width=w)
    for k in range(12):
        a = 2 * math.pi * k / 12 + 0.15 * t
        x0 = cx + r * 0.82 * math.cos(a)
        y0 = cy + r * 0.82 * math.sin(a)
        x1 = cx + r * 1.06 * math.cos(a)
        y1 = cy + r * 1.06 * math.sin(a)
        draw.line([x0, y0, x1, y1], fill=color + (alpha,), width=2)
    # Inner triangle, slowly rotating.
    pts = []
    for k in range(3):
        a = -math.pi / 2 + 2 * math.pi * k / 3 + 0.1 * t
        pts.append((cx + r * 0.42 * math.cos(a), cy + r * 0.42 * math.sin(a)))
    draw.polygon(pts, outline=color + (alpha,), width=2)
    draw.ellipse([cx - 4, cy - 4, cx + 4, cy + 4], fill=color + (alpha,))


def draw_traveller(draw, cx, feet_y, s, t, walk=0.0, rim=True):
    """Hooded traveller silhouette: indigo cloak, cyan/magenta rim, staff
    with amber orb, glowing chest sigil. Same figure in every shot."""
    bob = 3 * math.sin(2 * math.pi * 1.2 * t)
    sway = 0.03 * s * math.sin(2 * math.pi * 0.8 * t + walk)
    top_y = feet_y - 1.05 * s + bob
    # Rim light: offset copies peek out from behind the cloak.
    if rim:
        for dx, col in ((-3, CYAN), (3, MAGENTA)):
            pts = [(cx - 0.20 * s + dx, top_y + 0.28 * s),
                   (cx + 0.20 * s + dx, top_y + 0.28 * s),
                   (cx + 0.40 * s + dx + sway, feet_y),
                   (cx - 0.40 * s + dx + sway, feet_y)]
            draw.polygon(pts, fill=col + (150,))
    # Cloak.
    pts = [(cx - 0.20 * s, top_y + 0.28 * s),
           (cx + 0.20 * s, top_y + 0.28 * s),
           (cx + 0.42 * s + sway, feet_y),
           (cx + 0.30 * s + sway, feet_y - 0.06 * s),
           (cx + 0.10 * s, feet_y - 0.02 * s),
           (cx - 0.12 * s, feet_y - 0.05 * s),
           (cx - 0.30 * s + sway, feet_y - 0.02 * s),
           (cx - 0.42 * s + sway, feet_y)]
    draw.polygon(pts, fill=(12, 10, 34, 255))
    # Hood: rounded cap with a pointed tip.
    hx, hy = cx, top_y + 0.16 * s
    draw.ellipse([hx - 0.17 * s, hy - 0.15 * s, hx + 0.17 * s, hy + 0.17 * s],
                 fill=(12, 10, 34, 255))
    draw.polygon([(hx - 0.15 * s, hy - 0.05 * s), (hx + 0.15 * s, hy - 0.05 * s),
                  (hx + 0.02 * s, hy - 0.30 * s)], fill=(12, 10, 34, 255))
    # Face shadow + two glowing eyes.
    draw.ellipse([hx - 0.11 * s, hy - 0.08 * s, hx + 0.11 * s, hy + 0.12 * s],
                 fill=(4, 3, 12, 255))
    for ex in (-0.045, 0.045):
        draw.ellipse([hx + ex * s - 3, hy + 0.02 * s - 3,
                      hx + ex * s + 3, hy + 0.02 * s + 3],
                     fill=CYAN + (255,))
    # Staff in the right hand, amber orb on top.
    sx0, sy0 = cx + 0.34 * s, feet_y - 0.55 * s
    sx1, sy1 = cx + 0.44 * s, feet_y - 1.18 * s
    draw.line([sx0, sy0, sx1, sy1], fill=(40, 28, 60, 255), width=6)
    draw.ellipse([sx1 - 10, sy1 - 10, sx1 + 10, sy1 + 10],
                 fill=AMBER + (255,))
    # Chest sigil glow.
    draw.ellipse([cx - 7, top_y + 0.52 * s - 7, cx + 7, top_y + 0.52 * s + 7],
                 outline=CYAN + (230,), width=2)
    return (cx, top_y)


# --- Chrome polyhedron (icosahedron wireframe) ---
def icosa_vertices():
    phi = (1 + math.sqrt(5)) / 2
    v = []
    for a, b, c in [(0, 1, phi), (0, -1, phi), (0, 1, -phi), (0, -1, -phi),
                    (1, phi, 0), (-1, phi, 0), (1, -phi, 0), (-1, -phi, 0),
                    (phi, 0, 1), (-phi, 0, 1), (phi, 0, -1), (-phi, 0, -1)]:
        n = math.sqrt(a * a + b * b + c * c)
        v.append(np.array([a / n, b / n, c / n]))
    edges = set()
    for i in range(12):
        d = sorted(range(12), key=lambda j: np.linalg.norm(v[i] - v[j]))
        for j in d[1:6]:
            edges.add((min(i, j), max(i, j)))
    return v, sorted(edges)


ICO_V, ICO_E = icosa_vertices()


def draw_chrome(draw, cx, cy, size, t):
    """Rotating chrome wireframe icosahedron + portal ring."""
    ay, ax = 0.6 * t, 0.35 * t
    cy_, sy_ = math.cos(ay), math.sin(ay)
    cx_, sx_ = math.cos(ax), math.sin(ax)
    pts = []
    for v in ICO_V:
        x, y, z = v
        x, z = x * cy_ - z * sy_, x * sy_ + z * cy_
        y, z = y * cx_ - z * sx_, y * sx_ + z * cx_
        pts.append((cx + x * size, cy + y * size * 0.9, z))
    # Portal ring behind.
    draw.ellipse([cx - size * 1.55, cy - size * 1.55,
                  cx + size * 1.55, cy + size * 1.55],
                 outline=MAGENTA + (140,), width=3)
    draw.ellipse([cx - size * 1.35, cy - size * 1.35,
                  cx + size * 1.35, cy + size * 1.35],
                 outline=CYAN + (110,), width=2)
    for i, j in ICO_E:
        x0, y0, z0 = pts[i]
        x1, y1, z1 = pts[j]
        bright = int(140 + 115 * (z0 + z1) / 2)
        draw.line([x0, y0, x1, y1], fill=(bright, 230, 255, 230), width=3)
    for x, y, z in pts:
        r = 4 if z > 0 else 3
        draw.ellipse([x - r, y - r, x + r, y + r],
                     fill=(255, 255, 255, 240))


def ridge(draw, y_base, amp, color, phase, t, scroll=0.0):
    pts = [(0, H)]
    for x in range(0, W + 40, 40):
        y = (y_base + amp * math.sin((x + scroll) * 0.008 + phase)
             + amp * 0.5 * math.sin((x + scroll) * 0.021 + phase * 2))
        pts.append((x, y))
    pts.append((W, H))
    draw.polygon(pts, fill=color + (255,))


def frame_shot1(base, stars, f, t):
    img = base.copy().convert("RGBA")
    draw = ImageDraw.Draw(img)
    draw_stars(draw, stars, t)
    # Sigil ignites in the sky, traveller fades in below it.
    a = min(1.0, t / 2.5)
    glow, gdraw = glow_layer((W, H))
    # Dark disc behind the sigil so it reads against the bright nebula.
    gdraw.ellipse([W / 2 - 165, 380 - 165, W / 2 + 165, 380 + 165],
                  fill=(8, 6, 26, int(150 * a)))
    draw_sigil(gdraw, W / 2, 380, 130, t, color=CYAN, alpha=int(235 * a))
    add_glow(img, glow, blur=16)
    draw = ImageDraw.Draw(img)
    fade = min(1.0, max(0.0, (t - 0.8) / 2.0))
    if fade > 0:
        ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        od = ImageDraw.Draw(ov)
        draw_traveller(od, W / 2, 1080, 300, t)
        # Fade the figure in by scaling its alpha.
        alpha = ov.split()[3].point(lambda v: int(v * fade))
        ov.putalpha(alpha)
        img.alpha_composite(ov)
    return img


def frame_shot2(base, stars, f, t):
    img = base.copy().convert("RGBA")
    draw = ImageDraw.Draw(img)
    draw_stars(draw, stars, t)
    glow, gdraw = glow_layer((W, H))
    draw_chrome(gdraw, W / 2, 520, 210, t)
    add_glow(img, glow, blur=10)
    draw = ImageDraw.Draw(img)
    # Traveller small at the bottom, watching the chrome geometry.
    draw_traveller(draw, W / 2, 1180, 150, t)
    return img


def frame_shot3(base, stars, f, t):
    img = base.copy().convert("RGBA")
    draw = ImageDraw.Draw(img)
    draw_stars(draw, stars, t)
    # Guiding sigil orb floats ahead of the traveller.
    gx = W * 0.68 + 20 * math.sin(2 * math.pi * 0.3 * t)
    gy = 700 + 18 * math.sin(2 * math.pi * 0.7 * t)
    glow, gdraw = glow_layer((W, H))
    draw_sigil(gdraw, gx, gy, 46, t, color=CYAN, alpha=220)
    add_glow(img, glow, blur=14)
    draw = ImageDraw.Draw(img)
    ridge(draw, 980, 60, (24, 16, 60), 1.2, t, scroll=t * 60)
    ridge(draw, 1120, 80, (14, 10, 40), 3.1, t, scroll=t * 90)
    # Traveller walks left to right across the ridge.
    tx = W * 0.30 + (t - 12) * 22
    draw_traveller(draw, tx, 1120, 210, t, walk=t)
    return img


def frame_shot4(base, stars, f, t):
    img = base.copy().convert("RGBA")
    draw = ImageDraw.Draw(img)
    draw_stars(draw, stars, t)
    # Light burst from the centre + constellation sigil.
    cx, cy = W / 2, 560
    glow, gdraw = glow_layer((W, H))
    burst = min(1.0, (t - 18) / 2.0)
    for k in range(24):
        a = 2 * math.pi * k / 24 + 0.05 * t
        L = 120 + 260 * burst
        gdraw.line([cx, cy, cx + L * math.cos(a), cy + L * math.sin(a)],
                   fill=CYAN + (int(140 * burst),), width=2)
    gdraw.ellipse([cx - 90 * burst, cy - 90 * burst,
                   cx + 90 * burst, cy + 90 * burst],
                  fill=(255, 240, 200, int(120 * burst)))
    draw_sigil(gdraw, cx, cy, 150, t, color=(255, 220, 160), alpha=235)
    add_glow(img, glow, blur=18)
    draw = ImageDraw.Draw(img)
    # Chrome monolith rising from below.
    mh = min(1.0, (t - 19) / 3.0) * 420
    draw.polygon([(W / 2 - 90, 1280), (W / 2 - 60, 1280 - mh),
                  (W / 2 + 60, 1280 - mh), (W / 2 + 90, 1280)],
                 fill=(16, 12, 44, 255))
    draw.line([W / 2 - 60, 1280 - mh, W / 2 - 90, 1280],
              fill=CYAN + (200,), width=3)
    draw.line([W / 2 + 60, 1280 - mh, W / 2 + 90, 1280],
              fill=MAGENTA + (200,), width=3)
    return img


def frame_shot5(base, stars, f, t):
    img = base.copy().convert("RGBA")
    draw = ImageDraw.Draw(img)
    draw_stars(draw, stars, t)
    # Glowing horizon band.
    horizon = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    hd = ImageDraw.Draw(horizon)
    for i, y in enumerate(range(880, 1100, 6)):
        a = int(160 + 160 * (1 - abs(y - 990) / 110))
        hd.line([0, y, W, y], fill=(255, 140, 120, max(0, min(255, a))))
    hd.line([0, 990, W, 990], fill=(255, 200, 150, 255), width=6)
    horizon = horizon.filter(ImageFilter.GaussianBlur(4))
    img.alpha_composite(horizon)
    draw = ImageDraw.Draw(img)
    # Same traveller, same cloak + staff + sigil, before the horizon.
    zoom = 1.0 - 0.08 * ((t - 24) / 6.0)
    draw_traveller(draw, W / 2, 1150, 300 * zoom, t)
    glow, gdraw = glow_layer((W, H))
    draw_sigil(gdraw, W / 2, 330, 70, t, color=CYAN, alpha=200)
    add_glow(img, glow, blur=12)
    draw = ImageDraw.Draw(img)
    # Title, thin letterspaced caps.
    font = ImageFont.truetype(FONT_PATH, 44)
    title = "A S T R A L   A G E"
    tw = draw.textlength(title, font=font)
    draw.text(((W - tw) / 2, 180), title, font=font,
              fill=(235, 240, 255, 235))
    font2 = ImageFont.truetype(FONT_PATH, 22)
    sub = "o n e   m i n u t e   o f   s t a r   m a g i c"
    sw = draw.textlength(sub, font=font2)
    draw.text(((W - sw) / 2, 240), sub, font=font2,
              fill=(150, 220, 255, 200))
    return img


SHOTS = [
    (0, 6, frame_shot1),
    (6, 12, frame_shot2),
    (12, 18, frame_shot3),
    (18, 24, frame_shot4),
    (24, 30, frame_shot5),
]


def render_frame(base, stars, f):
    t = f / FPS
    for start, end, fn in SHOTS:
        if start <= t < end or (end == SECONDS and t >= start):
            return fn(base, stars, f, t).convert("RGB")
    return base.copy().convert("RGB")


def synth_audio(path, seconds=SECONDS, sr=44100):
    """Generative 80s New Age pad: detuned sines, slow envelopes, pentatonic
    arpeggio, soft shimmer. No samples, no borrowed audio."""
    rng = np.random.default_rng(SEED + 1)
    n = int(sr * seconds)
    t = np.arange(n) / sr
    # Chord progression (Hz): Am9 -> Fmaj7 -> Cmaj7 -> Gadd9, one per 7.5 s.
    chords = [
        [110.00, 164.81, 196.00, 246.94, 329.63],   # A2 E3 G3 B3 E4
        [87.31, 174.61, 220.00, 261.63, 329.63],    # F2 F3 A3 C4 E4
        [130.81, 164.81, 196.00, 246.94, 329.63],   # C3 E3 G3 B3 E4
        [98.00, 146.83, 196.00, 246.94, 293.66],    # G2 D3 G3 B3 D4
    ]
    pad = np.zeros(n)
    for ci, chord in enumerate(chords):
        s0, s1 = int(ci * seconds / 4 * sr), int((ci + 1) * seconds / 4 * sr)
        seg = np.arange(s1 - s0) / sr
        env = np.minimum(1.0, seg / 2.0) * np.minimum(
            1.0, (seconds / 4 - seg) / 2.0 + 0.25)
        env = np.clip(env, 0, 1) ** 1.5
        for freq in chord:
            for det in (-0.004, 0.0, 0.004):
                pad[s0:s1] += 0.05 * env * np.sin(
                    2 * np.pi * freq * (1 + det) * seg)
    # Pentatonic arpeggio, one soft pluck every 0.5 s.
    penta = [440.00, 523.25, 587.33, 659.25, 783.99, 880.00]
    arp = np.zeros(n)
    for k in range(int(seconds * 2)):
        s0 = int(k * 0.5 * sr)
        L = int(0.9 * sr)
        if s0 + L > n:
            break
        freq = penta[(k * 2 + (k // 4)) % len(penta)]
        seg = np.arange(L) / sr
        arp[s0:s0 + L] += 0.10 * np.exp(-3.0 * seg) * np.sin(
            2 * np.pi * freq * seg)
    # Soft shimmer: low-level filtered noise.
    noise = rng.standard_normal(n)
    kernel = np.ones(401) / 401
    noise = np.convolve(noise, kernel, mode="same")
    shimmer = 0.012 * noise / (np.max(np.abs(noise)) + 1e-9)
    mix = pad + arp + shimmer
    mix = mix / (np.max(np.abs(mix)) + 1e-9) * 0.85
    stereo = np.stack([mix, mix], axis=1)
    pcm = (np.clip(stereo, -1, 1) * 32767).astype(np.int16)
    with wave.open(path, "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    return path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out-dir", default=os.path.dirname(os.path.abspath(__file__)))
    ap.add_argument("--seconds", type=int, default=SECONDS)
    args = ap.parse_args()
    out_dir = args.out_dir
    os.makedirs(out_dir, exist_ok=True)
    rng = make_rng()
    base = nebula_base(rng)
    stars = make_stars(rng)
    video_path = os.path.join(out_dir, "video.mp4")
    audio_path = os.path.join(out_dir, "audio.wav")
    synth_audio(audio_path, seconds=args.seconds)
    cmd = ["ffmpeg", "-v", "error", "-y",
           "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}",
           "-r", str(FPS), "-i", "-",
           "-i", audio_path,
           "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "20",
           "-preset", "medium",
           "-c:a", "aac", "-b:a", "128k", "-shortest",
           "-movflags", "+faststart", video_path]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    total = FPS * args.seconds
    for f in range(total):
        frame = render_frame(base, stars, f)
        proc.stdin.write(frame.tobytes())
        if f % 120 == 0:
            print(f"frame {f}/{total}", flush=True)
    proc.stdin.close()
    rc = proc.wait()
    if rc != 0:
        print("ffmpeg failed", file=sys.stderr)
        sys.exit(1)
    os.remove(audio_path)
    print(video_path)


if __name__ == "__main__":
    main()
