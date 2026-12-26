"""Design Juno's dance (Mjlab-Juno-Dance): balance on two diagonal wheels with the other two legs
stretched out (right-front reaches forward + left-rear stretches back, hold; then the mirror),
then six quick trot steps in place. Writes the 50 Hz reference table and prints checks:
centre of mass on the line between the two wheels that are down, static joint torques
(the legs' own weight included), joint limits and joint speeds."""
import json
import math
import sys

import numpy as np

from design_lib import C0, D, J, LEGS, W0, Z0
from kin import rpy
from stand_lib import R_W, SUB

DT = 0.02
PERIOD = 10.0

RISE = 0.010  # body rises 1 cm for the holds: straighter standing legs, less knee torque

# Lifted-leg poses (hip, knee in deg; hip + = foot backward, knee - = shin forward).
FRONT_VIA = (25.0, -80.0)    # the paw comes up by folding first (as a real paw lift does) ...
FRONT_REACH = (-35.0, -38.0)  # ... then reaches forward, about 12 cm off the floor
REAR_VIA = (38.0, -65.0)     # the rear foot tucks up ...
REAR_REACH = (50.0, -5.0)    # ... then stretches straight back
BREATH = (3.0, 0.5)          # slow reach in and out during the hold (deg, Hz)

SIDES = {
  "A": dict(lift=("FR", "RL"), stance=("FL", "RR"), yaw=-0.30),  # head turns right to the paw
  "B": dict(lift=("FL", "RR"), stance=("FR", "RL"), yaw=+0.30),
}
FRONT = {"FL", "FR"}

# Timeline (s). Phases overlap a little.
T_PREP = {"A": (0.45, 1.05), "B": (3.95, 4.55)}  # shift the centre of mass onto the diagonal
T_LIFT = {"A": 0.95, "B": 4.45}
T_LOWER = {"A": 3.35, "B": 6.85}
LIFT_SEG = (0.35, 0.60, 0.20)   # fold time, reach time, reach starts this long after the fold
LOWER_SEG = (0.50, 0.35, 0.38)  # un-reach time, land time, landing starts this long after
KNEE_LAG = 0.05                 # knee follows the hip (upper joint leads)
T_DOWN = (7.40, 7.80)           # body back to normal height
T_PRANCE = 7.85                 # six quick diagonal steps: A B A B A B
STEP, N_STEPS, PRANCE_H = 0.32, 6, 0.028
T_END = T_PRANCE + STEP * N_STEPS


def ease(a):  # minimum-jerk 0 -> 1
  a = min(max(a, 0.0), 1.0)
  return a * a * a * (10 - 15 * a + 6 * a * a)


def ramp(t, t0, t1):
  return ease((t - t0) / (t1 - t0))


def legs_pose(bp, R, q, lifted):
  for l in LEGS:
    if l not in lifted:
      q[f"{l}_hip"], q[f"{l}_knee"] = J.leg_ik(l, bp, R, W0[l])
  return q


def line_offset(com, a, b):
  A, B = C0[a][:2], C0[b][:2]
  e = (B - A) / np.linalg.norm(B - A)
  n = np.array([-e[1], e[0]])
  return float(np.dot(com[:2] - A, n)), float(np.dot(com[:2] - A, e) / np.linalg.norm(B - A))


def body(t, dx_side):
  """Body height and fore-aft shift at time t."""
  dz = RISE * (ramp(t, *T_PREP["A"]) - ramp(t, *T_DOWN))
  dxa, dxb = dx_side["A"], dx_side["B"]
  dx = dxa * ramp(t, *T_PREP["A"]) + (dxb - dxa) * ramp(t, *T_PREP["B"]) - dxb * ramp(t, *T_DOWN)
  return dx, dz


def lifted_angles(leg, t, side, q_stand):
  """Hip, knee of a leg doing the stretch on this side (None while it stands)."""
  t0, t1 = T_LIFT[side], T_LOWER[side]
  if t < t0 or t > t1 + LOWER_SEG[2] + LOWER_SEG[1]:
    return None
  via, reach = (FRONT_VIA, FRONT_REACH) if leg in FRONT else (REAR_VIA, REAR_REACH)
  out = []
  for j, lag in ((0, 0.0), (1, KNEE_LAG)):
    st, v, r = q_stand[j], D(via[j]), D(reach[j])
    # lift: stand -> via -> reach (overlapping blends, no stop at the via point)
    a1 = ramp(t, t0 + lag, t0 + lag + LIFT_SEG[0])
    a2 = ramp(t, t0 + lag + LIFT_SEG[2], t0 + lag + LIFT_SEG[2] + LIFT_SEG[1])
    up = st + (v - st) * a1 + (r - v) * a2
    # hold: slow reach in/out, the paw and the back foot together
    if j == 0:
      sgn = -1.0 if leg in FRONT else 1.0  # front reaches further forward, rear further back
      w = ramp(t, t0 + 0.8, t0 + 1.1) * (1 - ramp(t, t1 - 0.3, t1))
      up += sgn * D(BREATH[0]) * w * math.sin(2 * math.pi * BREATH[1] * (t - t0 - 0.8))
    # lower: reach -> via -> stand
    b1 = ramp(t, t1 + lag, t1 + lag + LOWER_SEG[0])
    b2 = ramp(t, t1 + lag + LOWER_SEG[2], t1 + lag + LOWER_SEG[2] + LOWER_SEG[1])
    q = up + (v - r) * b1 + (st - v) * b2
    out.append(q)
  return tuple(out)


def head(t):
  ya, yb = SIDES["A"]["yaw"], SIDES["B"]["yaw"]
  yaw = (ya * ramp(t, 0.95, 1.55) - 0.5 * ya * ramp(t, 2.0, 3.2) + (yb - 0.5 * ya) * ramp(t, 3.6, 4.4)
         - 0.5 * yb * ramp(t, 5.5, 6.7) - 0.5 * yb * ramp(t, 6.9, 7.6))
  nod = -0.12 * ramp(t, 0.95, 1.55) + 0.12 * ramp(t, 6.9, 7.6)
  if T_PRANCE <= t <= T_END:  # nod on the beat (down with every A step)
    k = (t - T_PRANCE) / STEP
    if int(k) % 2 == 0:
      nod += 0.10 * math.sin(math.pi * (k - int(k))) ** 2
  return yaw, nod


def frame(t, dx_side, return_all=False):
  dx, dz = body(t, dx_side)
  bp = np.array([dx, 0.0, Z0 + dz])
  R = rpy(0, 0.0, 0)
  yaw, nod = head(t)
  q = dict(neck_yaw=yaw, head_nod=nod)
  lifted = {}
  for side, s in SIDES.items():
    for l in s["lift"]:
      q_st = J.leg_ik(l, bp, R, W0[l])
      a = lifted_angles(l, t, side, q_st)
      if a is not None:
        lifted[l] = a
  # prance: wheels straight up and down under the hip, diagonal pairs in turn
  if T_PRANCE <= t < T_END:
    k = int((t - T_PRANCE) / STEP)
    u = (t - T_PRANCE) / STEP - k
    pair = SIDES["A" if k % 2 == 0 else "B"]["lift"]
    for l in pair:
      tgt = W0[l] + np.array([0.0, 0.0, PRANCE_H * math.sin(math.pi * u) ** 2])
      lifted[l] = J.leg_ik(l, bp, R, tgt)
  for l, (h, k_) in lifted.items():
    q[f"{l}_hip"], q[f"{l}_knee"] = h, k_
  legs_pose(bp, R, q, lifted)
  P = J.fk(bp, R, q)
  com = J.com(P)
  wheel_h = {l: P[f"{l}_wheel"][0][2] - R_W for l in LEGS}
  stance = [l for l in LEGS if wheel_h[l] < 0.004]
  contact = []
  for l in LEGS:
    if wheel_h[l] < 0.004:
      contact.append(1 if l not in lifted else -1)
    elif wheel_h[l] < 0.012:
      contact.append(-1)
    else:
      contact.append(0)
  return dict(t=t, q=q, P=P, com=com, stance=stance, wheel_h=wheel_h, contact=contact,
              base_z=Z0 + dz, dx=dx, pitch=0.0)


def balance_shift(side):
  """Fore-aft body shift that puts the centre of mass on the diagonal during the hold."""
  a, b = SIDES[side]["stance"]
  t_hold = T_LIFT[side] + 1.0
  lo, hi = -0.04, 0.04
  dxs = {"A": 0.0, "B": 0.0}

  def off(dx):
    dxs[side] = dx
    # evaluate the hold pose with this shift (body() blends towards it)
    f = frame(t_hold, dxs)
    return line_offset(f["com"], a, b)[0]

  flo = off(lo)
  for _ in range(40):
    mid = 0.5 * (lo + hi)
    fm = off(mid)
    if fm * flo > 0:
      lo, flo = mid, fm
    else:
      hi = mid
  return 0.5 * (lo + hi)


DX = {"A": balance_shift("A"), "B": 0.0}
DX["B"] = 0.0
_b = balance_shift("B")
DX["B"] = _b


def torques(f, extra=0.0):
  M = J.mass + extra
  P, com, stance = f["P"], f["com"], f["stance"]
  if len(stance) == 2:
    off, s = line_offset(com, *stance)
    N = {stance[0]: M * 9.81 * (1 - s), stance[1]: M * 9.81 * s}
  else:
    A = np.array([[1.0] * len(stance), [C0[l][0] - com[0] for l in stance], [C0[l][1] - com[1] for l in stance]])
    sol = np.linalg.lstsq(A, np.array([M * 9.81, 0, 0]), rcond=None)[0]
    N = dict(zip(stance, sol))
  out = {}
  for l in LEGS:
    for j in ("hip", "knee"):
      jp = P[f"{l}_{'thigh' if j == 'hip' else 'shin'}"][0]
      m = sum(J.bodies[n].mass * 9.81 * ((P[n][0] + P[n][1] @ J.bodies[n].com)[0] - jp[0]) for n in SUB[(l, j)])
      if l in N:
        m -= (C0[l][0] - jp[0]) * N[l]
      out[f"{l}_{j}"] = m
  return out


JOINTS = ("FL_hip", "FL_knee", "FR_hip", "FR_knee", "RL_hip", "RL_knee", "RR_hip", "RR_knee",
          "neck_yaw", "head_nod")
frames = [frame(i * DT, DX) for i in range(int(round(PERIOD / DT)))]
q = np.array([[f["q"][j] for j in JOINTS] for f in frames])
qd = np.gradient(q, DT, axis=0)


def main():
  print(f"body shift for the holds: A {DX['A']*100:.1f} cm, B {DX['B']*100:.1f} cm (+ = forward), rise {RISE*100:.0f} cm")
  two = [f for f in frames if len(f["stance"]) == 2]
  offs = [abs(line_offset(f["com"], *f["stance"])[0]) for f in two]
  print(f"frames {len(frames)}; on two wheels for {len(two) * DT:.2f} s; "
        f"centre of mass off the diagonal at most {max(offs) * 1000:.1f} mm (mean {np.mean(offs) * 1000:.1f} mm)")
  for extra in (0.0, 0.25, 0.4):
    worst, where = 0.0, None
    for f in frames:
      T = torques(f, extra)
      for k, v in T.items():
        if abs(v) > worst:
          worst, where = abs(v), (f["t"], k)
    print(f"payload {extra:.2f} kg: max static joint torque {worst:.2f} N*m at t={where[0]:.2f} s ({where[1]})")
  lo = np.radians([-45, -110, -45, -110, -45, -110, -45, -110, -60, -45])
  hi = np.radians([60, 20, 60, 20, 60, 20, 60, 20, 60, 45])
  c, r = (lo + hi) / 2, (hi - lo) / 2 * 0.9
  viol = np.max(np.maximum(q - (c + r), (c - r) - q), axis=0)
  print("closest approach to soft limits (deg, negative = inside):", dict(zip(JOINTS, np.round(np.degrees(viol), 1))))
  print("max joint speed (deg/s):", dict(zip(JOINTS, np.round(np.degrees(np.abs(qd).max(axis=0)), 0))))
  low = min(min(f["wheel_h"][l] for l in LEGS) for f in frames)
  print(f"lowest wheel {low * 1000:.1f} mm (negative = into the floor)")
  for l in LEGS:
    print(f"  {l} wheel max height {max(f['wheel_h'][l] for f in frames) * 100:.1f} cm")
  for t in (0.0, 0.95, 1.2, 1.5, 1.8, 2.5, 3.3, 3.7, 4.1, 4.5, 5.3, 6.9, 7.6, 8.0, 8.1, 8.35, 9.5):
    f = frames[int(round(t / DT))]
    print(f"t={t:4.2f} stance {''.join(s + ' ' for s in f['stance']):12s} contact {f['contact']} "
          + " ".join(f"{j} {math.degrees(f['q'][j]):6.1f}" for j in JOINTS))
  out = dict(
    description="Juno dance: diagonal two-wheel balance with stretched legs (both sides), then six trot steps in place.",
    dt=DT, period=PERIOD, joint_names=list(JOINTS),
    joint_pos=np.round(q, 5).tolist(),
    base_height=[round(f["base_z"], 5) for f in frames],
    base_pitch=[0.0 for f in frames],
    wheel_contact=[f["contact"] for f in frames],
    wheel_order=list(LEGS),
  )
  path = sys.argv[1] if len(sys.argv) > 1 else "dance_motion.json"
  json.dump(out, open(path, "w"), separators=(",", ":"))
  print("wrote", path)


if __name__ == "__main__":
  main()
