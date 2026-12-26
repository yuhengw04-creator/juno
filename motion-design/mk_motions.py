"""v0.11 motion changes: refuse deeper + shorter hold, greeting paw higher/further and held longer, new nod and shake."""
import json, math, sys
import numpy as np
D = sys.argv[1]
LIM = np.radians([(-45, 60), (-110, 20)] * 4 + [(-60, 60), (-45, 45)])
def load(n): return json.load(open('%s/%s_motion.json' % (D, n)))
def save(n, m):
    q = np.clip(np.array(m['joint_pos']), LIM[:, 0], LIM[:, 1])
    m['joint_pos'] = np.round(q, 5).tolist(); m['period'] = round(len(q) * m['dt'], 3)
    json.dump(m, open('%s/%s_motion.json' % (D, n), 'w'))
def per_frame(m, n): return [k for k, v in m.items() if isinstance(v, list) and len(v) == n and k != 'joint_names']
def resample(m, idx):
    """idx: float frame positions; linear interpolation of every per-frame list"""
    n = len(m['joint_pos'])
    for k in per_frame(m, n):
        a = np.array(m[k], dtype=float)
        lo = np.floor(idx).astype(int).clip(0, n - 1); hi = (lo + 1).clip(0, n - 1); f = (idx - lo)
        if a.ndim == 1: m[k] = (a[lo] * (1 - f) + a[hi] * f).tolist()
        else: m[k] = (a[lo] * (1 - f)[:, None] + a[hi] * f[:, None]).tolist()
    if k == 'wheel_contact': pass
    return m

# ---- refuse: squat 1.25x deeper, hold 1.5 s shorter (rise starts at 3.5 s instead of 5.0 s)
m = load('refuse'); q = np.array(m['joint_pos']); s0 = q[0].copy()
legs = slice(0, 8)
q[:, legs] = s0[legs] + (q[:, legs] - s0[legs]) * 1.25
bh = np.array(m['base_height']); bh = bh[0] + (bh - bh[0]) * 1.25
m['joint_pos'], m['base_height'] = q.tolist(), bh.tolist()
keep = np.r_[0:175, 250:len(q)]                     # drop 3.5 s .. 5.0 s of the hold
for k in per_frame(m, len(q)): m[k] = [m[k][i] for i in keep]
m['description'] = 'Juno refuse v2: shake head no, squat on four legs with the weight back (deeper than v1), short hold, stand up.'
save('refuse', m)

# ---- greeting: right-front paw higher and reaching further, held ~0.6 s longer
m = load('greeting'); q = np.degrees(np.array(m['joint_pos']))
FRH, FRK = 2, 3
base = q[50, FRH]                                   # FR hip at 1.0 s, before the lift
lo = q[:, FRH].min()
w = np.clip((base - q[:, FRH]) / (base - lo), 0, 1)
w[:50] = 0; w[200:] = np.minimum(w[200:], 1)        # only the lift (1.0 .. 4.0 s)
q[:, FRH] -= 13 * w                                 # thigh further forward / up
q[:, FRK] += 7 * w                                  # knee a bit straighter: the paw reaches out
m['joint_pos'] = np.radians(q).tolist()
n = len(q); t = np.arange(n, dtype=float)
# stretch 2.0 .. 3.0 s (frames 100..150) to 1.6 s
idx = np.r_[t[:100], np.linspace(100, 150, 80, endpoint=False), t[150:]]
m = resample(m, idx)
wc = m['wheel_contact']; m['wheel_contact'] = [[int(round(v)) for v in r] if isinstance(r, list) else r for r in wc]
m['description'] = 'Juno greeting v10: like v9, but the right-front paw goes higher and reaches further, and stays up about 0.6 s longer.'
save('greeting', m)

# ---- nod and shake: from the stand, head only
ref = load('refuse'); s0 = np.array(ref['joint_pos'][0]); bh0 = ref['base_height'][0]; bp0 = ref['base_pitch'][0]; wc0 = ref['wheel_contact'][0]
def head_motion(name, j, keys, desc):
    tk = np.array([k[0] for k in keys]); vk = np.radians([k[1] for k in keys])
    T = np.arange(0, tk[-1] + 1e-9, 0.02)
    # smooth (cosine) between keys
    v = np.zeros_like(T)
    for i in range(len(tk) - 1):
        sel = (T >= tk[i]) & (T <= tk[i + 1])
        f = (T[sel] - tk[i]) / (tk[i + 1] - tk[i]); f = 0.5 - 0.5 * np.cos(math.pi * f)
        v[sel] = vk[i] * (1 - f) + vk[i + 1] * f
    q = np.tile(s0, (len(T), 1)); q[:, j] = v
    m = {'description': desc, 'dt': 0.02, 'period': 0, 'joint_names': ref['joint_names'], 'joint_pos': q.tolist(),
         'base_height': [bh0] * len(T), 'base_pitch': [bp0] * len(T), 'wheel_contact': [wc0] * len(T), 'wheel_order': ref['wheel_order']}
    save(name, m)
head_motion('nod', 9, [(0, 0), (0.3, 0), (0.65, 20), (1.0, -5), (1.35, 20), (1.7, -5), (2.0, 0), (2.3, 0)],
            'Juno nod: yes. From the stand, the head nods down twice, legs still.')
head_motion('shake', 8, [(0, 0), (0.3, 0), (0.6, 28), (1.0, -28), (1.4, 28), (1.8, -28), (2.1, 0), (2.4, 0)],
            'Juno shake: no. From the stand, the head turns left and right twice, legs still.')
for n in ['refuse', 'greeting', 'nod', 'shake']:
    m = load(n); q = np.degrees(np.array(m['joint_pos']))
    print(n, len(q), m['period'], 'min', q.min(0).round(1).tolist(), 'max', q.max(0).round(1).tolist())
