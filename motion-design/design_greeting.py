"""Design Juno's greeting: lean back, lift the right-front (FR) leg, wave twice, put it down,
lean forward again, nod twice. Writes the 50 Hz reference table used by the mjlab task and
prints balance (centre of mass inside the support polygon) and torque checks."""
import json
import math
import sys

import numpy as np

from design_lib import C0, D, J, LEGS, W0, Z0, loads, pose, torques

DT = 0.02  # 50 Hz, same as the policy
PERIOD = 8.0  # one greeting every 8 s (the rest of the period is standing still)

# Weight shift: the body settles back and down, chest lowered (feet stay put), so the centre of
# mass is low and inside the triangle FL-RL-RR before FR leaves the ground.
SHIFT_X, SHIFT_Z, SHIFT_PITCH = -0.090, -0.010, math.radians(6.0)  # pitch + = nose down

# Raised paw: held forward, about 20 cm ahead of the hip (FR hip, knee in degrees).
PAW = (-31.0, -80.0)       # hip 6 deg further forward to make up for the 6 deg chest-down tilt
PAW_LIFT = (-33.0, -86.0)  # the lift overshoots a little, then settles into the wave (follow-through)

# Timeline (s). Phases overlap a little; nothing holds still between phases.
T_SHIFT = (0.4, 1.4)      # lean back so the centre of mass is over FL-RL-RR
T_LIFT = (1.4, 2.1)       # paw up
T_WAVE = (2.1, 3.35)      # two waves at 1.6 Hz
T_LOWER = (3.35, 4.1)     # paw down, soft landing
T_UNSHIFT = (4.1, 5.0)    # lean forward again
T_NOD = 4.7               # nods start while the body is still coming forward

# Wave: the knee swings the paw up and down; the hip swings with it but leads by 60 deg
# (the upper joint moves first, the lower one follows, as in animal limbs). The second wave is
# smaller than the first.
WAVE_F = 1.6                      # Hz
WAVE_KNEE = (16.0, 12.0)          # deg, first and second wave
WAVE_HIP = (5.0, 4.0)
WAVE_LEAD = math.radians(60.0)

# Nods (head_nod, rad, + = nose down): a small lift before (anticipation), a quick down and a
# slower up, the second nod smaller, a small bounce at the end. About 2.5 nods per second.
NOD = [(0.10, -0.03), (0.18, 0.28), (0.22, 0.03), (0.17, 0.20), (0.24, -0.03), (0.25, 0.0)]
HEAD_UP = -0.15                   # looks up at the person; set while the body settles, then held still

# FR must be off the floor (0) / on the floor (1); other times "don't care" (-1).
FR_AIR = (1.65, 3.85)
FR_GROUND_BEFORE, FR_GROUND_AFTER = 1.4, 4.1


def smooth(a):
  a = min(max(a, 0.0), 1.0)
  return 0.5 - 0.5 * math.cos(math.pi * a)


def segments(start, value0, segs, t):
  """Chain of eased moves: [(duration, target)], each one starting where the last ended."""
  v = value0
  for dur, target in segs:
    if t <= start + dur:
      return v + (target - v) * smooth((t - start) / dur)
    start += dur
    v = target
  return v


WAVE_IN = 0.15  # the wave starts while the lift is still finishing, so there is no pause


def wave_osc(t):
  """Wave added on top of the held paw: (hip, knee) offsets in degrees and the envelope."""
  u = t - (T_WAVE[0] - WAVE_IN)
  dur = T_WAVE[1] - (T_WAVE[0] - WAVE_IN)
  if u <= 0 or u >= dur:
    return 0.0, 0.0, 0.0, 0.0
  ramp = smooth(u / 0.25) * (1 - smooth((u - (dur - 0.22)) / 0.22))
  k = 0 if u < 1.0 / WAVE_F else 1
  ph = 2 * math.pi * WAVE_F * u
  # first swing goes down (knee opens), continuing the settle after the lift; then up, down, up
  return (WAVE_HIP[k] * ramp * math.sin(ph + WAVE_LEAD), WAVE_KNEE[k] * ramp * math.sin(ph), ramp, ph)


def paw_hold(t, fr_st):
  """Paw path without the wave: lift (with overshoot), settle, hold."""
  if t < T_LIFT[1]:
    s = smooth((t - T_LIFT[0]) / (T_LIFT[1] - T_LIFT[0]))
    return tuple(a + (b - a) * s for a, b in zip(fr_st, PAW_LIFT))
  s = smooth((t - T_LIFT[1]) / 0.3)
  return tuple(a + (b - a) * s for a, b in zip(PAW_LIFT, PAW))


def head_nod(t):
  # The look-up (plus making up for the chest-down tilt) moves with the body settle only, so the
  # head is still while the paw moves. The nods come after the paw is down.
  look = (HEAD_UP - SHIFT_PITCH) * shift_amount(t)
  return look + (segments(T_NOD, 0.0, NOD, t) if t >= T_NOD else 0.0)


def shift_amount(t):
  if t < T_UNSHIFT[0]:
    return smooth((t - T_SHIFT[0]) / (T_SHIFT[1] - T_SHIFT[0]))
  return 1.0 - smooth((t - T_UNSHIFT[0]) / (T_UNSHIFT[1] - T_UNSHIFT[0]))


def base_shift(t):
  s = shift_amount(t)
  return SHIFT_X * s, SHIFT_Z * s, SHIFT_PITCH * s


def frame(t):
  dx, dz, pitch = base_shift(t)
  head = (0.0, head_nod(t))
  q_st, *_ = pose(dx, dz, pitch, None, head)  # all four legs on their footprints
  fr_st = (math.degrees(q_st["FR_hip"]), math.degrees(q_st["FR_knee"]))
  if t <= T_LIFT[0] or t >= T_LOWER[1]:
    fr = None
  elif t <= T_WAVE[1]:
    hold = paw_hold(t, fr_st)
    dh, dk, _, _ = wave_osc(t)
    fr = (hold[0] + dh, hold[1] + dk)
  else:
    s = smooth((t - T_LOWER[0]) / (T_LOWER[1] - T_LOWER[0]))
    fr = tuple(a + (b - a) * s for a, b in zip(PAW, fr_st))
  fr_rad = None if fr is None else (D(fr[0]), D(fr[1]))
  q, P, com, margin, stance = pose(dx, dz, pitch, fr_rad, head)
  # FR counts as standing while its wheel is within 5 mm of the floor
  fr_h = P["FR_wheel"][0][2] - J.R_w
  if fr is not None and fr_h < 0.005:
    q2, P2, com2, margin, stance = pose(dx, dz, pitch, None, head)
  if FR_AIR[0] <= t <= FR_AIR[1]:
    fr_contact = 0
  elif t < FR_GROUND_BEFORE or t > FR_GROUND_AFTER:
    fr_contact = 1
  else:
    fr_contact = -1
  return dict(t=t, q=q, P=P, com=com, margin=margin, stance=stance, base_z=Z0 + dz, dx=dx, pitch=pitch,
              fr_h=fr_h, contact=[1, fr_contact, 1, 1])


JOINTS = ("FL_hip", "FL_knee", "FR_hip", "FR_knee", "RL_hip", "RL_knee", "RR_hip", "RR_knee",
          "neck_yaw", "head_nod")

frames = [frame(i * DT) for i in range(int(round(PERIOD / DT)))]
q = np.array([[f["q"][j] for j in JOINTS] for f in frames])
qd = np.gradient(q, DT, axis=0)


def main():
  # checks
  worst = min(frames, key=lambda f: f["margin"])
  print(f"frames {len(frames)}, worst balance margin {worst['margin']*100:.1f} cm at t={worst['t']:.2f} s "
        f"(stance {worst['stance']})")
  for M_extra in (0.0, 0.25, 0.5):
    tmax, where = 0.0, None
    for f in frames:
      T = torques(f["P"], f["stance"], f["com"], J.mass + M_extra)
      for l, (F, th, tk) in T.items():
        for nm, v in (("hip", th), ("knee", tk)):
          if abs(v) > tmax:
            tmax, where = abs(v), (f["t"], l, nm)
    print(f"payload {M_extra:.2f} kg: max standing-leg torque {tmax:.2f} N*m at t={where[0]:.2f} s ({where[1]} {where[2]})")
  lo = np.radians([-45, -110, -45, -110, -45, -110, -45, -110, -60, -45])
  hi = np.radians([60, 20, 60, 20, 60, 20, 60, 20, 60, 45])
  soft_c, soft_r = (lo + hi) / 2, (hi - lo) / 2 * 0.9
  viol = np.max(np.maximum(q - (soft_c + soft_r), (soft_c - soft_r) - q), axis=0)
  print("closest approach to soft limits (deg, negative = inside):", dict(zip(JOINTS, np.round(np.degrees(viol), 1))))
  print("max joint speed (deg/s):", dict(zip(JOINTS, np.round(np.degrees(np.abs(qd).max(axis=0)), 0))))
  print("FR wheel max height above floor: %.3f m" % max(f["fr_h"] for f in frames))
  for t in (0.0, 1.4, 1.65, 2.1, 2.3, 2.6, 2.9, 3.2, 3.35, 3.85, 4.1, 4.8, 4.98, 5.2, 5.37, 5.61):
    f = frames[int(round(t / DT))]
    print(f"t={t:4.1f}: margin {f['margin']*100:5.1f} cm, stance {''.join(s[0:2]+' ' for s in f['stance'])}"
          f"| " + " ".join(f"{j} {math.degrees(f['q'][j]):5.1f}" for j in JOINTS))

  out = dict(
    description="Juno greeting: lean back, lift right-front leg, wave twice, lower, lean forward, nod twice.",
    dt=DT, period=PERIOD, joint_names=list(JOINTS),
    joint_pos=np.round(q, 5).tolist(),
    base_height=[round(f["base_z"], 5) for f in frames],
  base_pitch=[round(f["pitch"], 5) for f in frames],  # rad, + = nose down
    wheel_contact=[f["contact"] for f in frames],  # FL FR RL RR: 1 on floor, 0 in the air, -1 don't care
    wheel_order=list(LEGS),
  )
  path = sys.argv[1] if len(sys.argv) > 1 else "greeting_motion.json"
  json.dump(out, open(path, "w"), separators=(",", ":"))
  print("wrote", path)


if __name__ == "__main__":
  main()
