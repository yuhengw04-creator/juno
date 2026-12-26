"""Juno legged walk (wheels locked): a trot with big steps (v3). Diagonal pairs swing in turn
(FL+RR, then FR+RL); each leg is on the floor half of the 1.4 s cycle; 14 cm steps, 4 cm lift. Swing path: lift first, then carry forward, then set down (no scuffing).
Footholds follow the body: each foot lands half a stance-stride ahead of its neutral spot.

gait(t_cycle_phase, v, yaw_rate) gives wheel targets in the body frame; frame(t) builds the
demo clip (stand, step in place, speed up to WALK_V, walk, slow down, stand) and checks it."""
import math
import sys

import numpy as np

from design_lib import C0, D, J, LEGS, W0, Z0
from kin import rpy
from stand_lib import R_W, SUB

DT = 0.02
CYCLE = 1.4      # s, one full trot cycle (each pair swings once)
DUTY = 0.50       # fraction of the cycle a foot is on the floor
SWING_H = 0.04   # m, wheel lift at the top of the swing
RISE = 0.005      # body 0.5 cm above the normal stand: straighter legs, less knee torque
BOB = 0.003       # m, body dips this much at each hand-over (two feet landing)
WALK_V = 0.10000     # m/s, demo walking speed
PHASE = {"FL": 0.0, "RR": 0.0, "FR": 0.5, "RL": 0.5}
REAR_FWD = 0.015     # hind feet this much further under the body than in the stand
NEUTRAL = {l: np.array([W0[l][0] + (REAR_FWD if l[0] == "R" else 0.0), W0[l][1], R_W]) for l in LEGS}

# Demo timeline (s): stand, step in place, speed up, walk, slow down, step in place, stand.
T_STEP0, T_ACC0, T_ACC1, T_DEC0, T_DEC1, T_STEP1, PERIOD = 0.70, 1.40, 2.80, 5.40, 6.80, 7.70, 8.40


def ease(a):
  a = min(max(a, 0.0), 1.0)
  return a * a * a * (10 - 15 * a + 6 * a * a)


def speed(t):
  return WALK_V * (ease((t - T_ACC0) / (T_ACC1 - T_ACC0)) - ease((t - T_DEC0) / (T_DEC1 - T_DEC0)))


def body_x(t):
  # integral of speed(t), numerically (fine for the design, 1 ms steps)
  n = int(t / 0.001)
  ts = np.arange(n) * 0.001 + 0.0005
  return float(sum(speed(x) for x in ts) * 0.001)


def stepping(t):
  return T_STEP0 <= t < T_STEP1


def leg_phase(l, t):
  """Phase in [0,1) since the stepping started; stance for [0, DUTY), swing after."""
  return ((t - T_STEP0) / CYCLE + PHASE[l]) % 1.0


def swing_window(l, t):
  """(lift-off time, touch-down time) of the swing that contains t."""
  ph = leg_phase(l, t)
  t_lo = t - (ph - DUTY) * CYCLE
  return t_lo, t_lo + (1 - DUTY) * CYCLE


def foothold(l, t_td, xb):
  """Where the foot lands (world): half a stance-stride ahead of its neutral spot."""
  return NEUTRAL[l] + np.array([xb(t_td) + speed(t_td) * DUTY * CYCLE / 2, 0.0, 0.0])


class Walk:
  def __init__(self):
    ts = np.arange(0.0, PERIOD + 1.0, 0.001)
    v = np.array([speed(x) for x in ts])
    self._ts, self._x = ts, np.concatenate([[0.0], np.cumsum((v[1:] + v[:-1]) / 2 * 0.001)])

  def xb(self, t):
    return float(np.interp(t, self._ts, self._x))

  def foot(self, l, t):
    """World wheel-centre target of leg l at time t."""
    xb = self.xb
    if not stepping(t):
      if t < T_STEP0:
        return NEUTRAL[l] + np.array([xb(t), 0, 0])
      return self.foot(l, T_STEP1 - 1e-6) if self._planted(l, T_STEP1 - 1e-6) else NEUTRAL[l] + np.array([xb(t), 0, 0])
    ph = leg_phase(l, t)
    # first lift of each leg starts from its neutral spot
    if ph < DUTY:  # stance: stays where it landed
      t_td = t - ph * CYCLE
      if t_td < T_STEP0 + 1e-9:
        return NEUTRAL[l] + np.array([xb(T_STEP0), 0, 0])
      return foothold(l, t_td, xb)
    t_lo, t_td = swing_window(l, t)
    p0 = self.foot(l, t_lo - 1e-6) if t_lo > T_STEP0 + 1e-9 else NEUTRAL[l] + np.array([xb(T_STEP0), 0, 0])
    p1 = foothold(l, t_td, xb)
    if t_td > T_STEP1:  # last step lands back on the neutral spot
      p1 = NEUTRAL[l] + np.array([xb(T_STEP1), 0, 0])
    s = (t - t_lo) / (t_td - t_lo)
    sx = ease((s - 0.12) / 0.76)          # carry forward after the lift, finish before the set-down
    sz = math.sin(math.pi * min(max(s, 0.0), 1.0)) ** 1.5  # quick lift, soft landing
    return p0 + (p1 - p0) * sx + np.array([0, 0, SWING_H * sz])

  def _planted(self, l, t):
    return leg_phase(l, t) < DUTY


W = Walk()


def frame(t):
  xb = W.xb(t)
  bob = 0.0
  if stepping(t):
    # dip a little when a pair lands (hand-over at phase 0 and 0.5)
    ph = ((t - T_STEP0) / CYCLE * 2) % 1.0
    bob = -BOB * math.exp(-((min(ph, 1 - ph)) / 0.12) ** 2)
  rise = RISE * (ease((t - 0.2) / 0.5) - ease((t - T_STEP1 - 0.05) / 0.5))
  bp = np.array([xb, 0.0, Z0 + rise + bob])
  R = rpy(0, 0, 0)
  q = {"neck_yaw": 0.0, "head_nod": 0.0}
  feet = {}
  for l in LEGS:
    feet[l] = W.foot(l, t)
    q[f"{l}_hip"], q[f"{l}_knee"] = J.leg_ik(l, bp, R, feet[l])
  P = J.fk(bp, R, q)
  com = J.com(P)
  wheel_h = {l: P[f"{l}_wheel"][0][2] - R_W for l in LEGS}
  stance = [l for l in LEGS if wheel_h[l] < 0.002]
  contact = [1 if wheel_h[l] < 0.002 else (0 if wheel_h[l] > 0.008 else -1) for l in LEGS]
  return dict(t=t, q=q, P=P, com=com, stance=stance, wheel_h=wheel_h, contact=contact, base=bp, v=speed(t))


def torques(f, extra=0.0):
  M = J.mass + extra
  P, com, stance = f["P"], f["com"], f["stance"]
  C = {l: P[f"{l}_wheel"][0] - np.array([0, 0, R_W]) for l in stance}
  if len(stance) == 2:
    a, b = stance
    e = (C[b][:2] - C[a][:2]); L = np.linalg.norm(e); e /= L
    s = float(np.dot(com[:2] - C[a][:2], e) / L)
    N = {a: M * 9.81 * (1 - s), b: M * 9.81 * s}
  else:
    A = np.array([[1.0] * len(stance), [C[l][0] - com[0] for l in stance], [C[l][1] - com[1] for l in stance]])
    N = dict(zip(stance, np.linalg.lstsq(A, np.array([M * 9.81, 0, 0]), rcond=None)[0]))
  out = {}
  for l in LEGS:
    for j in ("hip", "knee"):
      jp = P[f"{l}_{'thigh' if j == 'hip' else 'shin'}"][0]
      m = sum(J.bodies[n].mass * 9.81 * ((P[n][0] + P[n][1] @ J.bodies[n].com)[0] - jp[0]) for n in SUB[(l, j)])
      if l in N:
        m -= (C[l][0] - jp[0]) * N[l]
      out[f"{l}_{j}"] = m
  return out


JOINTS = ("FL_hip", "FL_knee", "FR_hip", "FR_knee", "RL_hip", "RL_knee", "RR_hip", "RR_knee")
frames = [frame(i * DT) for i in range(int(round(PERIOD / DT)))]
q = np.array([[f["q"][j] for j in JOINTS] for f in frames])
qd = np.gradient(q, DT, axis=0)


def main():
  print(f"cycle {CYCLE} s ({1 / CYCLE:.2f} Hz), duty {DUTY}, swing {SWING_H * 100:.1f} cm, demo speed {WALK_V} m/s, "
        f"stride {WALK_V * CYCLE * 100:.1f} cm per cycle, distance walked {W.xb(PERIOD) * 100:.0f} cm")
  two = [f for f in frames if len(f["stance"]) == 2]
  print(f"on two wheels {len(two) * DT:.2f} s of {PERIOD} s")
  for extra in (0.0, 0.4):
    worst, where = 0.0, None
    for f in frames:
      for k, v in torques(f, extra).items():
        if abs(v) > worst:
          worst, where = abs(v), (f["t"], k)
    print(f"payload {extra:.1f} kg: max static joint torque {worst:.2f} N*m at t={where[0]:.2f} ({where[1]})")
  lo = np.radians([-45, -110] * 4)
  hi = np.radians([60, 20] * 4)
  c, r = (lo + hi) / 2, (hi - lo) / 2 * 0.9
  viol = np.max(np.maximum(q - (c + r), (c - r) - q), axis=0)
  print("closest approach to soft limits (deg, negative = inside):", dict(zip(JOINTS, np.round(np.degrees(viol), 1))))
  print("max joint speed (deg/s):", dict(zip(JOINTS, np.round(np.degrees(np.abs(qd).max(axis=0)), 0))))
  print("lowest wheel (mm):", round(min(min(f["wheel_h"].values()) for f in frames) * 1000, 1),
        " highest swing (cm):", round(max(max(f["wheel_h"].values()) for f in frames) * 100, 1))
  # foot slip check: a planted wheel must not move
  slip = 0.0
  for f0, f1 in zip(frames, frames[1:]):
    for l in set(f0["stance"]) & set(f1["stance"]):
      slip = max(slip, np.linalg.norm(f1["P"][f"{l}_wheel"][0][:2] - f0["P"][f"{l}_wheel"][0][:2]))
  print(f"planted wheels move at most {slip * 1000:.2f} mm per frame")


if __name__ == "__main__":
  main()
