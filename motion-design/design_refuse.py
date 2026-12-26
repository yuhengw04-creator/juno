"""Design Juno's "refuse to go forward" (guide-dog intelligent disobedience): shake the head "no",
then squat on all four legs with the weight a little back and hold it, then stand up again.
(v2: no look-up before the shake; Leo found it unnatural.) Writes the 50 Hz reference table for the mjlab task and prints checks."""
import json
import math
import sys

import numpy as np

from design_lib import D, J, LEGS, Z0, pose, torques

DT = 0.02
PERIOD = 8.0

# Squat: body stays level, drops 5.5 cm and moves 4 cm back; feet stay put, all four wheels down.
SQUAT_X, SQUAT_Z = -0.040, -0.055

T_SHAKE = 0.4     # head shake "no" with the neck (neck_yaw + = turn left); head stays level
T_SQUAT = 1.45    # squat starts while the last small shake is finishing
T_RISE = 5.0      # stand up again
# Two shakes, second one smaller, about 1.8 shakes per second; ends centred.
SHAKE = [(0.25, 0.26), (0.28, -0.26), (0.26, 0.16), (0.22, -0.08), (0.18, 0.0)]
# Squat with a small follow-through: go 4% deeper, then settle.
SQUAT = [(0.85, 1.04), (0.30, 1.0)]
RISE = 1.1


def smooth(a):
  a = min(max(a, 0.0), 1.0)
  return 0.5 - 0.5 * math.cos(math.pi * a)


def segments(start, value0, segs, t):
  v = value0
  for dur, target in segs:
    if t <= start + dur:
      return v + (target - v) * smooth((t - start) / dur)
    start += dur
    v = target
  return v


def squat_amount(t):
  if t < T_RISE:
    return segments(T_SQUAT, 0.0, SQUAT, t)
  return 1.0 - smooth((t - T_RISE) / RISE)


def head(t):
  return segments(T_SHAKE, 0.0, SHAKE, t), 0.0  # (neck_yaw, head_nod)


def frame(t):
  s = squat_amount(t)
  dx, dz = SQUAT_X * s, SQUAT_Z * s
  q, P, com, margin, stance = pose(dx, dz, 0.0, None, head(t))
  return dict(t=t, q=q, P=P, com=com, margin=margin, stance=stance, base_z=Z0 + dz, pitch=0.0)


JOINTS = ("FL_hip", "FL_knee", "FR_hip", "FR_knee", "RL_hip", "RL_knee", "RR_hip", "RR_knee",
          "neck_yaw", "head_nod")
frames = [frame(i * DT) for i in range(int(round(PERIOD / DT)))]


def main():
  q = np.array([[f["q"][j] for j in JOINTS] for f in frames])
  qd = np.gradient(q, DT, axis=0)
  print(f"frames {len(frames)}, worst balance margin {min(f['margin'] for f in frames)*100:.1f} cm, "
        f"lowest body {min(f['base_z'] for f in frames)*100:.1f} cm (standing {Z0*100:.1f})")
  for extra in (0.0, 0.25, 0.5):
    tmax = max(max(max(abs(a[1]), abs(a[2])) for a in torques(f["P"], f["stance"], f["com"], J.mass + extra).values())
               for f in frames)
    print(f"payload {extra:.2f} kg: max leg torque {tmax:.2f} N*m")
  lo = np.radians([-45, -110, -45, -110, -45, -110, -45, -110, -60, -45])
  hi = np.radians([60, 20, 60, 20, 60, 20, 60, 20, 60, 45])
  c, r = (lo + hi) / 2, (hi - lo) / 2 * 0.9
  viol = np.max(np.maximum(q - (c + r), (c - r) - q), axis=0)
  print("closest approach to soft limits (deg, negative = inside):", dict(zip(JOINTS, np.round(np.degrees(viol), 1))))
  print("max joint speed (deg/s):", dict(zip(JOINTS, np.round(np.degrees(np.abs(qd).max(axis=0)), 0))))
  out = dict(
    description="Juno refuse: shake head no, squat on four legs with the weight back, hold, stand up.",
    dt=DT, period=PERIOD, joint_names=list(JOINTS),
    joint_pos=np.round(q, 5).tolist(),
    base_height=[round(f["base_z"], 5) for f in frames],
    base_pitch=[0.0 for f in frames],
    wheel_contact=[[1, 1, 1, 1] for f in frames],
    wheel_order=list(LEGS),
  )
  path = sys.argv[1] if len(sys.argv) > 1 else "refuse_motion.json"
  json.dump(out, open(path, "w"), separators=(",", ":"))
  print("wrote", path)


if __name__ == "__main__":
  main()
