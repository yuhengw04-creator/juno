"""Helpers for designing Juno's rear-wheel stand: poses with only the two rear wheels on the floor,
static joint torques that include the legs' own weight."""
import math
import numpy as np
from design_lib import J, D, W0, C0, Z0
from kin import LEGS, rpy

R_W = J.R_w
SOFT = {"hip": (D(-39.75), D(54.75)), "knee": (D(-103.5), D(13.5))}


def subtree(name):
  out, stack = [], [J.bodies[name]]
  while stack:
    b = stack.pop()
    out.append(b.name)
    stack.extend(b.children)
  return out


SUB = {(l, j): subtree(f"{l}_{'thigh' if j == 'hip' else 'shin'}") for l in LEGS for j in ("hip", "knee")}


def place(q, pitch, base_xy=(0.0, 0.0), contact_legs=("RL", "RR")):
  """FK with the base pitched, then shifted so the lowest contact wheel touches z=0."""
  Rb = rpy(0, pitch, 0)
  P = J.fk(np.array([base_xy[0], base_xy[1], 0.0]), Rb, q)
  dz = -min(P[f"{l}_wheel"][0][2] - R_W for l in contact_legs)
  bp = np.array([base_xy[0], base_xy[1], dz])
  return J.fk(bp, Rb, q), bp


def static_torques(P, stance, M=None):
  """Joint torques (N*m) holding the pose still; ground loads shared to keep the COM balanced."""
  M = J.mass if M is None else M
  com = J.com(P)
  C = {l: P[f"{l}_wheel"][0] - np.array([0, 0, R_W]) for l in stance}
  if len(stance) == 2:
    N = {l: M * 9.81 / 2 for l in stance}
  else:
    A = np.array([[1.0] * len(stance), [C[l][0] - com[0] for l in stance], [C[l][1] - com[1] for l in stance]])
    sol = np.linalg.lstsq(A, np.array([M * 9.81, 0, 0]), rcond=None)[0] if len(stance) > 3 else np.linalg.solve(A, [M * 9.81, 0, 0])
    N = dict(zip(stance, sol))
  extra = M / J.mass  # payload scales the body weight; legs keep their own mass
  out = {}
  for l in LEGS:
    for j in ("hip", "knee"):
      jp = P[f"{l}_{'thigh' if j == 'hip' else 'shin'}"][0]
      m = 0.0
      for n in SUB[(l, j)]:
        b = J.bodies[n]
        p, R = P[n]
        m += b.mass * 9.81 * ((p + R @ b.com)[0] - jp[0])
      if l in N:
        m -= (C[l][0] - jp[0]) * N[l]
      out[f"{l}_{j}"] = m
  return out, com, C
