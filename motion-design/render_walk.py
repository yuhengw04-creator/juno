"""Render the walk design: side view and front-right view side by side, camera follows the body,
checkered floor fixed to the ground so the steps read. usage: render_walk.py OUTDIR PART NPARTS"""
import contextlib, io, math, os, sys
import numpy as np
import matplotlib.image as mpimg
with contextlib.redirect_stdout(io.StringIO()):
  import render_greeting as R
import design_walk as G

W1, H1 = 480, 360
CELL = 0.05
C1, C2 = np.array([0.84, 0.85, 0.87]), np.array([0.70, 0.72, 0.75])


def raster(parts, el, az, W, H, cen, span):
  """render_greeting.rasterize with a checkered floor drawn per pixel (ray / floor plane)."""
  e, a = math.radians(el), math.radians(az)
  fwd = -np.array([math.cos(e) * math.cos(a), math.cos(e) * math.sin(a), math.sin(e)])
  right = np.cross(fwd, [0, 0, 1]); right /= np.linalg.norm(right); up = np.cross(right, fwd)
  sc = min(W, H) / span
  U, V = np.meshgrid(np.arange(W) + 0.5, np.arange(H) + 0.5)
  A = (U - W / 2) / sc
  B = (H / 2 - V) / sc
  base = cen[None, None, :] + A[..., None] * right + B[..., None] * up
  d = -base[..., 2] / fwd[2] if abs(fwd[2]) > 1e-9 else np.full((H, W), np.inf)
  Pw = base + d[..., None] * fwd
  chk = ((np.floor(Pw[..., 0] / CELL) + np.floor(Pw[..., 1] / CELL)) % 2 == 0)
  img = np.where(chk[..., None], C1, C2) * 0.97
  far = np.abs(Pw[..., 1]) > 0.45
  img[far] = 0.93
  zb = np.where(far, np.inf, d)
  return R_raster_with(parts, fwd, right, up, sc, cen, W, H, img, zb)


def R_raster_with(parts, fwd, right, up, sc, cen, W, H, img, zb):
  L = -fwd * 0.6 + up * 0.6 + right * 0.3; L /= np.linalg.norm(L)
  T = np.concatenate([t for t, _ in parts]); C = np.concatenate([np.tile(c, (len(t), 1)) for t, c in parts])
  Pc = T - cen
  px = W / 2 + (Pc @ right) * sc; py = H / 2 - (Pc @ up) * sc; d = Pc @ fwd
  N = np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0]); N /= np.linalg.norm(N, axis=1)[:, None] + 1e-12
  col = C * (0.35 + 0.65 * np.abs(N @ L))[:, None]
  x0, x1 = np.floor(px.min(1)), np.ceil(px.max(1)); y0, y1 = np.floor(py.min(1)), np.ceil(py.max(1))
  small = ((x1 - x0) <= 2) & ((y1 - y0) <= 2)
  K = 8
  medium = ~small & ((x1 - x0) <= K) & ((y1 - y0) <= K)
  # medium triangles, all at once: test a KxK pixel block at each triangle's corner
  mi = np.nonzero(medium)[0]
  if len(mi):
    ox, oy = np.meshgrid(np.arange(K), np.arange(K))
    X = x0[mi][:, None] + ox.ravel()[None, :] + 0.5
    Y = y0[mi][:, None] + oy.ravel()[None, :] + 0.5
    xs, ys, ds = px[mi], py[mi], d[mi]
    den = (ys[:, 1] - ys[:, 2]) * (xs[:, 0] - xs[:, 2]) + (xs[:, 2] - xs[:, 1]) * (ys[:, 0] - ys[:, 2])
    den = np.where(np.abs(den) < 1e-9, np.nan, den)[:, None]
    w0 = ((ys[:, 1:2] - ys[:, 2:3]) * (X - xs[:, 2:3]) + (xs[:, 2:3] - xs[:, 1:2]) * (Y - ys[:, 2:3])) / den
    w1 = ((ys[:, 2:3] - ys[:, 0:1]) * (X - xs[:, 2:3]) + (xs[:, 0:1] - xs[:, 2:3]) * (Y - ys[:, 2:3])) / den
    w2 = 1 - w0 - w1
    ins = (w0 >= -1e-6) & (w1 >= -1e-6) & (w2 >= -1e-6) & (X < W) & (Y < H) & (X >= 0) & (Y >= 0)
    Z = w0 * ds[:, 0:1] + w1 * ds[:, 1:2] + w2 * ds[:, 2:3]
    tri = np.broadcast_to(np.arange(len(mi))[:, None], X.shape)[ins]
    pix = (Y[ins].astype(int) * W + X[ins].astype(int))
    zz = Z[ins]
    order = np.lexsort((zz, pix))
    pix_o = pix[order]; first = np.r_[True, pix_o[1:] != pix_o[:-1]]
    sel = order[first]
    p_sel = pix[sel]; near = zz[sel] < zb.ravel()[p_sel]
    zb.ravel()[p_sel[near]] = zz[sel][near]
    img.reshape(-1, 3)[p_sel[near]] = col[mi[tri[sel][near]]]
  for i in np.nonzero(~small & ~medium)[0]:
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
  idx = np.nonzero(small)[0]
  cx = np.clip(px[idx].mean(1).astype(int), 0, W - 1); cy = np.clip(py[idx].mean(1).astype(int), 0, H - 1)
  cd = d[idx].mean(1)
  order = np.lexsort((cd, cy * W + cx))
  flat = (cy * W + cx)[order]; first = np.r_[True, flat[1:] != flat[:-1]]
  sel = order[first]
  pix = cy[sel] * W + cx[sel]; near = cd[sel] < zb.ravel()[pix]
  zb.ravel()[pix[near]] = cd[sel][near]
  img.reshape(-1, 3)[pix[near]] = col[idx[sel][near]]
  return img


def render(t):
  f = G.frames[int(round(t / G.DT)) % len(G.frames)]
  xb = f["base"][0]
  parts = R.scene(f)
  side = raster(parts, 9.0, -90.0, W1, H1, np.array([xb, 0.0, 0.235]), 0.70)
  quarter = raster(parts, 17.0, -38.0, W1, H1, np.array([xb + 0.01, 0.0, 0.22]), 0.76)
  return np.concatenate([side, np.ones((H1, 6, 3)), quarter], axis=1)


if __name__ == "__main__":
  out, part, nparts = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
  os.makedirs(out, exist_ok=True)
  fps = 25.0
  times = np.arange(0.0, G.PERIOD, 1.0 / fps)
  for k, t in enumerate(times):
    if k % nparts != part:
      continue
    mpimg.imsave(os.path.join(out, f"f{k:04d}.png"), np.clip(render(t), 0, 1))
  print("done", part)
