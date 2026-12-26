import os, numpy as np, math
from kin import Juno, LEGS, polygon_margin, rpy
D = math.radians
_HERE = os.path.dirname(os.path.abspath(__file__))
_XML = [os.path.join(_HERE, "..", "sim", "juno_mjlab_head.xml")]
J = Juno(next(p for p in _XML if os.path.exists(p)))
Q0 = {"FL_hip":D(25),"FR_hip":D(25),"FL_knee":D(-50),"FR_knee":D(-50),"RL_hip":D(33),"RR_hip":D(33),"RL_knee":D(-45),"RR_knee":D(-45)}
_P = J.fk(np.zeros(3), np.eye(3), Q0)
Z0 = -min(p[2] for p in J.wheel_contacts(_P).values())
P0 = J.fk(np.array([0,0,Z0]), np.eye(3), Q0)
W0 = {l: P0[f"{l}_wheel"][0] for l in LEGS}
C0 = J.wheel_contacts(P0)

def pose(dx, dz, pitch, fr=None, head=(0.0, 0.0), dy=0.0, roll=0.0):
    bp = np.array([dx, dy, Z0+dz]); R = rpy(roll, pitch, 0)
    q = dict(neck_yaw=head[0], head_nod=head[1])
    for l in LEGS:
        if l == "FR" and fr is not None:
            q["FR_hip"], q["FR_knee"] = fr; continue
        q[f"{l}_hip"], q[f"{l}_knee"] = J.leg_ik(l, bp, R, W0[l])
    P = J.fk(bp, R, q); com = J.com(P)
    stance = [l for l in LEGS if not (l == "FR" and fr is not None)]
    m = polygon_margin(com[:2], [C0[l][:2] for l in stance])
    return q, P, com, m, stance

def loads(stance, com, M):
    A = np.array([[1.0]*len(stance), [C0[l][0]-com[0] for l in stance], [C0[l][1]-com[1] for l in stance]])
    b = np.array([M*9.81, 0, 0])
    if len(stance) == 3: return dict(zip(stance, np.linalg.solve(A, b)))
    F, *_ = np.linalg.lstsq(A, b, rcond=None); return dict(zip(stance, F))

def torques(P, stance, com, M):
    F = loads(stance, com, M); out = {}
    for l in stance:
        hip = P[f"{l}_thigh"][0]; knee = P[f"{l}_shin"][0]; c = C0[l]
        out[l] = (F[l], F[l]*(c[0]-hip[0]), F[l]*(c[0]-knee[0]))
    return out
