"""Small numpy kinematics for Juno, read from the mjlab XML: forward kinematics, centre of mass,
planar 2-link leg IK, support polygon margin. Offline design tool (no MuJoCo needed)."""
import math
import xml.etree.ElementTree as ET

import numpy as np

LEGS = ("FL", "FR", "RL", "RR")


def quat2mat(q):
  w, x, y, z = q / np.linalg.norm(q)
  return np.array([
    [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
    [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
    [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
  ])


def axis_angle(axis, ang):
  a = np.asarray(axis, float)
  a = a / np.linalg.norm(a)
  K = np.array([[0, -a[2], a[1]], [a[2], 0, -a[0]], [-a[1], a[0], 0]])
  return np.eye(3) + math.sin(ang) * K + (1 - math.cos(ang)) * K @ K


def rpy(roll, pitch, yaw):
  return axis_angle((0, 0, 1), yaw) @ axis_angle((0, 1, 0), pitch) @ axis_angle((1, 0, 0), roll)


def _f(s, n=3, default=None):
  if s is None:
    return np.array(default, float)
  return np.array([float(v) for v in s.split()][:n], float)


class Body:
  def __init__(self, el):
    self.name = el.get("name")
    self.pos = _f(el.get("pos"), 3, (0, 0, 0))
    self.quat = _f(el.get("quat"), 4, (1, 0, 0, 0))
    j = el.find("joint")
    self.joint = (j.get("name"), _f(j.get("axis"), 3, (0, 0, 1))) if j is not None else None
    inr = el.find("inertial")
    self.mass = float(inr.get("mass")) if inr is not None else 0.0
    self.com = _f(inr.get("pos"), 3, (0, 0, 0)) if inr is not None else np.zeros(3)
    self.children = [Body(c) for c in el.findall("body")]


class Juno:
  def __init__(self, xml_path, wheel_radius=0.0389):
    root = ET.parse(xml_path).getroot()
    self.base = Body(root.find("worldbody").find("body"))
    self.R_w = wheel_radius
    self.bodies = {}

    def index(b):
      self.bodies[b.name] = b
      for c in b.children:
        index(c)

    index(self.base)
    self.mass = sum(b.mass for b in self.bodies.values())
    # leg geometry (x-z plane)
    self.leg = {}
    for leg in LEGS:
      th, sh, wh = (self.bodies[f"{leg}_{n}"] for n in ("thigh", "shin", "wheel"))
      self.leg[leg] = dict(hip=th.pos.copy(), L1=-sh.pos[2], L2=-wh.pos[2], dy=sh.pos[1] + wh.pos[1])

  def fk(self, base_p, base_R, q):
    """World pose of every body. q: dict joint name -> angle (missing joints = 0)."""
    out = {}

    def go(b, p, R):
      p = p + R @ b.pos if b is not self.base else np.asarray(base_p, float)
      R = R @ quat2mat(b.quat) if b is not self.base else np.asarray(base_R, float)
      if b.joint is not None:
        R = R @ axis_angle(b.joint[1], q.get(b.joint[0], 0.0))
      out[b.name] = (p, R)
      for c in b.children:
        go(c, p, R)

    go(self.base, None, None)
    return out

  def com(self, poses):
    s = np.zeros(3)
    for n, b in self.bodies.items():
      p, R = poses[n]
      s += b.mass * (p + R @ b.com)
    return s / self.mass

  def wheel_contacts(self, poses):
    return {leg: poses[f"{leg}_wheel"][0] - np.array([0, 0, self.R_w]) for leg in LEGS}

  def leg_ik(self, leg, base_p, base_R, wheel_world):
    """Hip and knee angles that put the wheel centre at wheel_world (in the leg plane).
    Knee bends backward (negative)."""
    g = self.leg[leg]
    d = base_R.T @ (np.asarray(wheel_world) - (base_p + base_R @ g["hip"]))
    x, z = d[0], d[2]
    L1, L2 = g["L1"], g["L2"]
    D2 = x * x + z * z
    c = (D2 - L1 * L1 - L2 * L2) / (2 * L1 * L2)
    if c > 1 or c < -1:
      raise ValueError(f"{leg}: wheel out of reach ({math.sqrt(D2):.3f} m)")
    k = -math.acos(c)
    phi = math.atan2(-x, -z)
    h = phi - math.atan2(L2 * math.sin(k), L1 + L2 * math.cos(k))
    return h, k


def polygon_margin(pt, poly):
  """Signed distance from 2D point to a convex polygon (positive inside)."""
  poly = np.asarray(poly)
  c = poly.mean(axis=0)
  ang = np.arctan2(poly[:, 1] - c[1], poly[:, 0] - c[0])
  poly = poly[np.argsort(ang)]  # counter-clockwise
  m = np.inf
  for i in range(len(poly)):
    a, b = poly[i], poly[(i + 1) % len(poly)]
    e = b - a
    n = np.array([-e[1], e[0]]) / np.linalg.norm(e)  # inward normal for CCW polygon
    m = min(m, float(np.dot(pt - a, n)))
  return m
