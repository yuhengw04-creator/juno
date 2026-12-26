"""Render Juno's greeting reference with the real link meshes (z-buffer, flat shading).
usage: python3 render_greeting.py stills OUT.png      key frames in a grid
       python3 render_greeting.py frames DIR FPS      every frame as PNG for an animation"""
import contextlib
import io
import math
import os
import struct
import sys

import numpy as np

with contextlib.redirect_stdout(io.StringIO()):
  import design_greeting as G
from kin import LEGS

_HERE = os.path.dirname(os.path.abspath(__file__))
MESH = os.path.join(_HERE, "..", "sim", "meshes")
COL = {"shell": (0.93, 0.93, 0.90), "servo": (0.25, 0.25, 0.27), "metal": (0.62, 0.64, 0.66)}
ROLLER = (0.12, 0.12, 0.12)
FLOOR = (0.80, 0.82, 0.84)


def stl(fn):
  b = open(os.path.join(MESH, fn), "rb").read()
  n = struct.unpack("<I", b[80:84])[0]
  a = np.frombuffer(b[84:84 + n * 50], dtype=np.dtype([("n", "<3f4"), ("v", "<9f4"), ("x", "<u2")]))
  return a["v"].reshape(-1, 3, 3).astype(float)


MESHES = {}
for fn in os.listdir(MESH):
  link, mat = fn[:-4].rsplit("_", 1)
  MESHES.setdefault(link, []).append((stl(fn), COL[mat]))


def ellipsoid(a, b, n=10, m=6):
  us, vs = np.linspace(0, 2 * np.pi, n + 1), np.linspace(-np.pi / 2, np.pi / 2, m + 1)
  P = lambda u, v: np.array([b * np.cos(v) * np.cos(u), b * np.cos(v) * np.sin(u), a * np.sin(v)])
  T = []
  for i in range(n):
    for j in range(m):
      p00, p10, p01, p11 = P(us[i], vs[j]), P(us[i + 1], vs[j]), P(us[i], vs[j + 1]), P(us[i + 1], vs[j + 1])
      T += [(p00, p10, p11), (p00, p11, p01)]
  return np.array(T)


ELL = ellipsoid(0.020, 0.007)


def scene(frame):
  P = frame["P"]
  parts = []
  for link, meshes in MESHES.items():
    p, R = P[link]
    for T, c in meshes:
      parts.append((np.einsum("ij,nkj->nki", R, T) + p, c))
  for leg in LEGS:
    for i in range(12):
      p, R = P[f"{leg}_roller{i}"]
      parts.append((np.einsum("ij,nkj->nki", R, ELL) + p, ROLLER))
  return parts


def floor(cx, cy, s):
  a, b, c, d = (np.array([cx + x, cy + y, 0.0]) for x, y in ((-s, -s), (s, -s), (s, s), (-s, s)))
  return [(np.array([[a, b, c], [a, c, d]]), FLOOR)]


def rasterize(parts, el, az, W, H, cen, span):
  e, a = math.radians(el), math.radians(az)
  fwd = -np.array([math.cos(e) * math.cos(a), math.cos(e) * math.sin(a), math.sin(e)])
  right = np.cross(fwd, [0, 0, 1]); right /= np.linalg.norm(right); up = np.cross(right, fwd)
  L = -fwd * 0.6 + up * 0.6 + right * 0.3; L /= np.linalg.norm(L)
  sc = min(W, H) / span
  T = np.concatenate([t for t, _ in parts]); C = np.concatenate([np.tile(c, (len(t), 1)) for t, c in parts])
  Pc = T - cen
  px = W / 2 + (Pc @ right) * sc; py = H / 2 - (Pc @ up) * sc; d = Pc @ fwd
  N = np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0]); N /= np.linalg.norm(N, axis=1)[:, None] + 1e-12
  col = C * (0.35 + 0.65 * np.abs(N @ L))[:, None]
  img = np.ones((H, W, 3)); zb = np.full((H, W), np.inf)
  x0, x1 = np.floor(px.min(1)), np.ceil(px.max(1)); y0, y1 = np.floor(py.min(1)), np.ceil(py.max(1))
  small = ((x1 - x0) <= 2) & ((y1 - y0) <= 2)
  for i in np.nonzero(~small)[0]:  # big triangles: barycentric fill
    xs, ys, ds = px[i], py[i], d[i]
    xa, xb = int(max(0, x0[i])), int(min(W - 1, x1[i])); ya, yb = int(max(0, y0[i])), int(min(H - 1, y1[i]))
    if xa > xb or ya > yb:
      continue
    X, Y = np.meshgrid(np.arange(xa, xb + 1) + 0.5, np.arange(ya, yb + 1) + 0.5)
    den = (ys[1] - ys[2]) * (xs[0] - xs[2]) + (xs[2] - xs[1]) * (ys[0] - ys[2])
    if abs(den) < 1e-9:
      continue
    w0 = ((ys[1] - ys[2]) * (X - xs[2]) + (xs[2] - xs[1]) * (Y - ys[2])) / den
    w1 = ((ys[2] - ys[0]) * (X - xs[2]) + (xs[0] - xs[2]) * (Y - ys[2])) / den
    w2 = 1 - w0 - w1
    m = (w0 >= -1e-6) & (w1 >= -1e-6) & (w2 >= -1e-6)
    if not m.any():
      continue
    Z = w0 * ds[0] + w1 * ds[1] + w2 * ds[2]
    sub = zb[ya:yb + 1, xa:xb + 1]; m &= Z < sub
    sub[m] = Z[m]; img[ya:yb + 1, xa:xb + 1][m] = col[i]
  idx = np.nonzero(small)[0]  # tiny triangles: one pixel each at the centroid
  cx = np.clip(px[idx].mean(1).astype(int), 0, W - 1); cy = np.clip(py[idx].mean(1).astype(int), 0, H - 1)
  cd = d[idx].mean(1)
  order = np.lexsort((cd, cy * W + cx))  # by pixel, then nearest first
  flat = (cy * W + cx)[order]; first = np.r_[True, flat[1:] != flat[:-1]]
  sel = order[first]
  pix = cy[sel] * W + cx[sel]; near = cd[sel] < zb.ravel()[pix]
  zb.ravel()[pix[near]] = cd[sel][near]
  img.reshape(-1, 3)[pix[near]] = col[idx[sel][near]]
  return img


VIEW = (14.0, -40.0)  # elevation, azimuth: front-right 3/4 view, so the waving paw is in front
W, H = 560, 520
f0 = G.frames[0]
CEN = np.array([0.02, 0.0, 0.20])
SPAN = 0.62


def frame_image(t):
  f = G.frames[int(round(t / G.DT)) % len(G.frames)]
  return rasterize(scene(f) + floor(0.0, 0.0, 0.45), *VIEW, W, H, CEN, SPAN), f


if __name__ == "__main__":
  mode = sys.argv[1]
  if mode == "stills":
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import font_manager
    try:
      font_manager.fontManager.addfont("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc")
      plt.rcParams["font.family"] = "Noto Sans CJK JP"
    except Exception:
      pass
    keys = [(0.0, "0.0 s stand"), (1.5, "1.5 s sit back"), (2.3, "2.3 s lift right front leg"), (2.65, "2.65 s wave: up"),
            (3.0, "3.0 s wave: down"), (4.5, "4.5 s leg back down"), (5.85, "5.85 s nod"), (6.2, "6.2 s head up, back to stand")]
    fig, axs = plt.subplots(2, 4, figsize=(W / 100 * 4, H / 100 * 2 + 0.6))
    for ax, (t, title) in zip(axs.ravel(), keys):
      img, f = frame_image(t)
      ax.imshow(img); ax.set_axis_off(); ax.set_title(title, fontsize=12)
      print(f"t={t}: done", flush=True)
    plt.tight_layout(); plt.savefig(sys.argv[2], dpi=100); plt.close()
  else:
    out, fps = sys.argv[2], float(sys.argv[3])
    part, nparts = (int(sys.argv[4]), int(sys.argv[5])) if len(sys.argv) > 5 else (0, 1)
    os.makedirs(out, exist_ok=True)
    import matplotlib.image as mpimg
    times = np.arange(0.0, 7.2, 1.0 / fps)
    for k, t in enumerate(times):
      if k % nparts != part:
        continue
      img, _ = frame_image(t)
      mpimg.imsave(os.path.join(out, f"f{k:04d}.png"), np.clip(img, 0, 1))
    print("frames done", part)
