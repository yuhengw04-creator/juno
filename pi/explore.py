"""Auto-explore: Juno drives around by itself on its wheels while the lidar builds the map, the way a robot vacuum maps
a home before its first clean. It knows its own size: every move is checked against a box the size of the dog (wheels,
legs, head) plus a safety margin, so it does not run into things.

v0.12, frontier exploration (what lidar robot vacuums do):
  - the map knows three kinds of cell: wall, floor (a lidar beam crossed it) and unknown;
  - a "frontier" is floor next to unknown: the edge of what has been seen. The dog plans a path on the floor (walls
    grown by half the dog's width) to the nearest frontier, drives along it, and plans again; as it moves, the lidar
    sees past the edge and the frontier moves back;
  - a frontier it cannot reach (path blocked, no progress, too long) goes on a "don't try" list;
  - when no reachable frontier is left the map is complete: it drives back to where it started, and the map is saved.
Close to things it uses the reflexes of v0.11: turn on the spot only when the dog's box can swing through the turn,
slide sideways on the mecanum wheels, back off; a turn that does not turn gets more power.
Stuck (wheels turning but the lidar says the dog is not moving for 3 s): back off, turn away, re-plan; twice at the
same goal and the goal goes on the "don't try" list.

Stops by itself after `secs`, on STOP, when disarmed, when the joystick is used, or when the lidar goes quiet."""
import math
import threading
import time

import numpy as np
from collections import deque

# the dog's box in its own frame (m): x forward from the lidar, y left
BOX_FRONT, BOX_BACK, BOX_HALF_W = 0.30, 0.24, 0.19
MARGIN = 0.10                 # keep at least this much between the box and anything
TURN_R = math.hypot(max(BOX_FRONT, BOX_BACK), BOX_HALF_W) + 0.06   # room needed to turn on the spot
FWD_PCT, FWD_MAX_PCT, TURN_PCT, BACK_PCT, SIDE_PCT = 25, 40, 35, 22, 30
TURN_MAX_PCT = 60            # a turn that does not turn (wheels slipping, carpet) gets more power, up to this
BOXED_GIVE_UP = 25.0         # s boxed in with no way out: end the run
CELL = 0.5                    # m, the "where have I been" grid
G = 0.1                       # m, the planning grid (the lidar map at 10 cm)
INFLATE = BOX_HALF_W + 0.06   # walls grown by this much: the dog's middle must stay this far from any wall
INFLATE_WIDE = BOX_HALF_W + MARGIN + 0.08   # first try paths that keep well away from walls; the tight one only when needed
FRONTIER_MIN = 4              # cells: smaller edges of the unknown (gaps between chair legs) are not worth a visit
GOAL_NEAR = 0.35              # m: close enough to a frontier
BLACK_R = 0.5                 # m: a "don't try" spot covers this much
DONE_PLANS = 4                # no frontier in this many plans in a row: the map is complete
FOOT_R = 0.45                 # m around the dog: never a wall on the plan (the dog itself is there)
TRAPPED = 40                  # fewer reachable cells than this: the plan is boxed in, not finished
SOFT_R = 1.0                  # m: within this of the dog the plan may pass closer to walls than INFLATE (the reflexes take over)
DIRS = np.radians(np.arange(-180, 180, 15))


def clearance(pts, h):
    """how far (m) the dog's box can move in direction h (rad, dog frame, left positive) before the margin touches a point.
    Moving sideways or backwards uses the box's side / back as the leading edge."""
    if pts is None or len(pts) == 0:
        return 3.0
    c, s = math.cos(h), math.sin(h)
    u = c * pts[:, 0] + s * pts[:, 1]          # along the move
    v = -s * pts[:, 0] + c * pts[:, 1]         # across it
    # half-width of the box across the move, and how far its leading edge sticks out along the move
    half = abs(s) * (BOX_FRONT + BOX_BACK) / 2 + abs(c) * BOX_HALF_W
    lead = (BOX_FRONT if c >= 0 else BOX_BACK) * abs(c) + BOX_HALF_W * abs(s)
    hit = (np.abs(v) < half + MARGIN) & (u > 0)
    if not hit.any():
        return 3.0
    return float(max(0.0, u[hit].min() - lead - MARGIN))


def _inside(pts, grow):
    """points inside the dog's box grown by `grow` (m)"""
    return (pts[:, 0] < BOX_FRONT + grow) & (pts[:, 0] > -BOX_BACK - grow) & (np.abs(pts[:, 1]) < BOX_HALF_W + grow)


def can_rotate(pts, sign, upto=30, grow=0.04):
    """can the dog turn on the spot by `upto` degrees (sign +1 = left) without its box touching anything?
    Points already inside the bare box are the dog's own parts and are ignored."""
    if pts is None or len(pts) == 0:
        return True
    pts = pts[~_inside(pts, 0.0)]
    for a in np.radians(np.arange(6, upto + 1, 6)):
        c, s = math.cos(-sign * a), math.sin(-sign * a)       # the world turns the other way in the dog's frame
        q = np.stack([c * pts[:, 0] - s * pts[:, 1], s * pts[:, 0] + c * pts[:, 1]], 1)
        if _inside(q, grow).any():
            return False
    return True


# ---- planning on the map (10 cm grid: 0 unknown, 1 floor, 2 wall)
def grow(mask, r):
    out = mask.copy()
    for dy in range(-r, r + 1):
        for dx in range(-r, r + 1):
            if (dx or dy) and dx * dx + dy * dy <= r * r + r:
                out |= np.roll(np.roll(mask, dy, 0), dx, 1)
    return out


def _box_sum(m, r):
    c = np.pad(m.astype(np.int32), r).cumsum(0).cumsum(1)
    c = np.pad(c, ((1, 0), (1, 0)))
    k = 2 * r + 1
    return c[k:, k:] - c[:-k, k:] - c[k:, :-k] + c[:-k, :-k]


def plan(grid, start, home=None, black=(), near_skip=0.5):
    """try a path that keeps well clear of walls first, then a tight one (doorways)"""
    path, left = plan1(grid, start, home, black, near_skip, INFLATE_WIDE)
    if path is None:
        path, left = plan1(grid, start, home, black, near_skip, INFLATE)
    if path is None and left == -1:          # hemmed in close by (a chair, the handler's legs): let the plan squeeze out
        path, left = plan1(grid, start, home, black, near_skip, INFLATE, SOFT_R)
    return path, left


def plan1(grid, start, home=None, black=(), near_skip=0.5, inflate=INFLATE, soft_r=0.4):
    """path (list of (x, y) m) from start to the best frontier, or to `home` when given. None: nothing reachable.
    Also returns how many frontier cells are left that can be reached."""
    n = grid.shape[0]
    h = n // 2
    occ, free, unk = grid == 2, grid == 1, grid == 0
    sx, sy = int(math.floor(start[0] / G)) + h, int(math.floor(start[1] / G)) + h
    if not (0 <= sx < n and 0 <= sy < n):
        return None, 0
    yy, xx = np.ogrid[:n, :n]
    foot = ((xx - sx) ** 2 + (yy - sy) ** 2) <= (FOOT_R / G) ** 2
    occ = occ & ~foot                        # where the dog stands cannot be a wall (its own legs, a hand on the tail)
    free = free | foot
    blocked = grow(occ, int(math.ceil(inflate / G)))
    soft = free & ~occ & (((xx - sx) ** 2 + (yy - sy) ** 2) <= (soft_r / G) ** 2)   # near the dog the reflexes keep it off walls: let the plan through narrow gaps
    ok = ((free & ~blocked) | soft).ravel()
    dist = np.full(n * n, -1, np.int32)
    par = np.full(n * n, -1, np.int32)
    s0 = sy * n + sx
    dist[s0] = 0
    q = deque([s0])
    while q:
        i = q.popleft()
        d = dist[i] + 1
        y, x = divmod(i, n)
        for j, good in ((i - 1, x > 0), (i + 1, x < n - 1), (i - n, y > 0), (i + n, y < n - 1)):
            if good and dist[j] < 0 and ok[j]:
                dist[j] = d
                par[j] = i
                q.append(j)
    reach = (dist >= 0).reshape(n, n)
    if int((reach & ~(((xx - sx) ** 2 + (yy - sy) ** 2) <= (soft_r / G) ** 2)).sum()) < TRAPPED:
        return None, -1                       # boxed in on the plan: not the same as "nothing left to see"
    if home is not None:
        hx, hy = int(math.floor(home[0] / G)) + h, int(math.floor(home[1] / G)) + h
        cand = reach & (((xx - hx) ** 2 + (yy - hy) ** 2) <= 9)
        cost = np.where(cand.ravel(), dist + 0.0, np.inf)
        left = 0
    else:
        edge = free & ~occ & (np.roll(unk, 1, 0) | np.roll(unk, -1, 0) | np.roll(unk, 1, 1) | np.roll(unk, -1, 1))
        edge &= _box_sum(edge, 2) >= FRONTIER_MIN                       # a real opening, not a speck
        near_edge = grow(edge, 2) & reach                                # a reachable cell next to it
        far = ((xx - sx) ** 2 + (yy - sy) ** 2) > (near_skip / G) ** 2   # not the dog's own blind spots right beside it
        cand = near_edge & far
        for bx, by in black:
            bxi, byi = int(math.floor(bx / G)) + h, int(math.floor(by / G)) + h
            cand &= ((xx - bxi) ** 2 + (yy - byi) ** 2) > (BLACK_R / G) ** 2
        left = int(cand.sum())
        cost = np.where(cand.ravel(), dist + 0.0, np.inf)
    k = int(np.argmin(cost))
    if not np.isfinite(cost[k]):
        return None, left
    path = []
    while k >= 0:
        y, x = divmod(k, n)
        path.append(((x - h + 0.5) * G, (y - h + 0.5) * G))
        k = par[k]
    return path[::-1], left


def waypoint(path, pose, ahead=0.5, pts=None):
    """the first point of the path at least `ahead` m from the dog (or the end). With pts: a nearer one when the
    straight line to it would cut a corner"""
    if pts is not None:
        for a in (ahead, 0.3, 0.15):
            x, y = waypoint(path, pose, a)
            rel = (math.atan2(y - pose[1], x - pose[0]) - pose[2] + math.pi) % (2 * math.pi) - math.pi
            if clearance(pts, rel) > 0.12:
                return x, y
        return waypoint(path, pose, ahead)
    for x, y in path:
        if math.hypot(x - pose[0], y - pose[1]) >= ahead:
            return x, y
    return path[-1]


def nearest(pts):
    return float(np.hypot(pts[:, 0], pts[:, 1]).min()) if pts is not None and len(pts) else 9.0


class Explorer:
    def __init__(self, body, lidar, log=None):
        self.body, self.lidar, self.log = body, lidar, log or (lambda s: None)
        self.on, self.why, self.t0, self.secs = False, '', 0.0, 0
        self.stop_ev = threading.Event()
        self.visits = {}
        self.goal, self.goal_t = None, 0.0
        self.stuck_t, self.stuck_xy = 0.0, None
        self.escape_until, self.escape_dir = 0.0, 0.0
        self.moved = 0.0
        self.turn_pct, self.turn_ref, self.boxed_t = TURN_PCT, None, 0.0
        self.path, self.target, self.black, self.left = None, None, [], 0
        self.phase, self.home = 'explore', (0.0, 0.0)
        self.lock = threading.Lock()

    # ---- control
    def start(self, secs=600):
        if self.on:
            return False, 'already exploring'
        if self.lidar is None:
            return False, 'no lidar'
        if not getattr(self.body, 'armed', False):
            return False, 'not_armed'
        if hasattr(self.body, 'mega') and not self.body.mega:
            return False, 'wheels not connected (the Mega does not answer)'
        self.secs = max(20, min(1800, int(secs)))
        self.stop_ev.clear()
        self.on, self.why, self.t0, self.moved = True, 'exploring', time.time(), 0.0
        self.goal, self.stuck_xy, self.path, self.target, self.black = None, None, None, None, []
        self.phase = 'explore'
        with self.lidar.lock:
            self.home = (float(self.lidar.map.pose[0]), float(self.lidar.map.pose[1]))
        threading.Thread(target=self._loop, daemon=True).start()
        return True, ''

    def stop(self, why='stopped'):
        self.stop_ev.set()
        if self.on:
            self.why = why
        self.on = False

    def state(self):
        return {'on': self.on, 'why': self.why, 't': round(time.time() - self.t0) if self.t0 else 0, 'secs': self.secs,
                'cells': len(self.visits), 'moved_m': round(self.moved, 1), 'phase': self.phase, 'frontier': self.left,
                'skipped': len(self.black),
                'path': [round(v * 100) for p in (self.path or [])[::3] for v in p],
                'target': [round(v * 100) for v in self.target] if self.target else None}

    # ---- helpers
    def _scan_pose(self):
        L = self.lidar
        with L.lock:
            p = L.scan
            fresh = p is not None and time.time() - L.scan_t < 0.6
            pose = L.map.pose.copy()
        return (p if fresh else None), pose

    def _visit(self, x, y):
        k = (int(math.floor(x / CELL)), int(math.floor(y / CELL)))
        self.visits[k] = self.visits.get(k, 0) + 1

    def _novelty(self, pose, h, dist=1.0):
        a = pose[2] + h
        x, y = pose[0] + dist * math.cos(a), pose[1] + dist * math.sin(a)
        n = self.visits.get((int(math.floor(x / CELL)), int(math.floor(y / CELL))), 0)
        return 1.0 / (1.0 + n / 5.0)

    def _choose(self, pts, pose):
        best, best_h = -1e9, 0.0
        for h in DIRS:
            cl = clearance(pts, h)
            if cl < 0.25:
                continue
            score = min(cl, 2.0) + 1.2 * self._novelty(pose, h) - 0.35 * abs(h) / math.pi
            if self.goal is not None:                           # keep the current direction unless another is clearly better
                d = abs((pose[2] + h - self.goal + math.pi) % (2 * math.pi) - math.pi)
                score += 0.4 * max(0.0, 1 - d / math.radians(45))
            if score > best:
                best, best_h = score, h
        return (best_h if best > -1e9 else None)

    def _cmd(self, vy=0.0, w=0.0, vx=0.0):
        self.body.drive(vx, vy, w, src='explore', ttl=0.5)

    def _turn(self, rel, pose, now):
        """turn on the spot toward rel (rad, left positive); more power when the heading does not change"""
        if self.turn_ref is None or now - self.turn_ref[0] > 2.5:
            self.turn_ref = (now, pose[2])
        elif now - self.turn_ref[0] > 1.5:
            d = abs((pose[2] - self.turn_ref[1] + math.pi) % (2 * math.pi) - math.pi)
            if d < math.radians(3):
                self.turn_pct = min(TURN_MAX_PCT, self.turn_pct + 8)
            self.turn_ref = (now, pose[2])
        sign = 1 if rel > 0 else -1
        if abs(rel) > math.radians(150) and now - getattr(self, 'turn_last', (-9, 0))[0] < 1.0:
            sign = self.turn_last[1]                                  # behind the dog: keep turning the same way
        self.turn_last = (now, sign)
        self._cmd(0, -self.turn_pct if sign > 0 else self.turn_pct)  # w > 0 turns right; sign > 0 is to the left

    def _unblock(self, pts, pose, now, rel):
        """the way ahead is closed: turn if the turn is free, else slide sideways, else back off. False: boxed in"""
        sign = 1 if rel >= 0 else -1
        if now - getattr(self, 'ub_t', -9) < 2.0:          # keep turning the way it started (no left-right dithering)
            sign = self.ub_sign
        for sg in (sign, -sign):
            if can_rotate(pts, sg):
                if sg != getattr(self, 'ub_sign', 0) or now - getattr(self, 'ub_t', -9) > 2.0:
                    self.ub_t = now
                self.ub_sign = sg
                self._turn(sg * 1.0, pose, now)
                self.why = 'turning away'
                return True
        left, right = clearance(pts, math.pi / 2), clearance(pts, -math.pi / 2)
        if max(left, right) > 0.15:
            self._cmd(0, 0, -SIDE_PCT if left >= right else SIDE_PCT)  # vx > 0 slides right
            self.why = 'sliding sideways'
            return True
        if clearance(pts, math.pi) > 0.12:
            self._cmd(-BACK_PCT, 0)
            self.why = 'backing off'
            return True
        return False

    def _grid(self):
        L = self.lidar
        with L.lock:
            return L.map.grid10()

    def _plan(self, pose, now):
        g = self._grid()
        home = self.home if self.phase == 'home' else None
        path, left = plan(g, pose[:2], home=home, black=self.black)
        self.left = left
        self.path, self.plan_t = path, now
        self.target = path[-1] if path else None
        if path:
            ln = sum(math.hypot(path[i + 1][0] - path[i][0], path[i + 1][1] - path[i][1]) for i in range(len(path) - 1))
            if self.target != getattr(self, '_last_target', None) and (self._last_target is None or
                                                                       math.hypot(self.target[0] - self._last_target[0], self.target[1] - self._last_target[1]) > 0.4):
                self.deadline, self.goal_stuck = now + 15 + 8 * ln, 0
                self._last_target = self.target
        return path

    def _give_up_goal(self, why):
        if self.target and self.phase == 'explore':
            self.black.append(self.target)
            self.log('explore: skip (%.1f, %.1f): %s' % (self.target[0], self.target[1], why))
        self.path, self.target, self._last_target = None, None, None

    def _slide_to(self, pts, rel, pct=None):
        """mecanum: move straight toward rel (rad, dog frame, left positive) without turning. False: no room that way"""
        if clearance(pts, rel) < 0.1:
            return False
        p = pct or FWD_PCT
        self._cmd(p * math.cos(rel), 0, -SIDE_PCT / FWD_PCT * p * math.sin(rel))
        return True

    # ---- the loop
    def _loop(self):
        last_xy, quiet_t = None, time.time()
        self.plan_t, self.deadline, self.goal_stuck, self._last_target, done_n = 0.0, 0.0, 0, None, 0
        self.lidar.exploring = True
        try:
            while not self.stop_ev.is_set():
                time.sleep(0.2)
                if time.time() - self.t0 > self.secs:
                    self.why = 'time up (%d s)' % self.secs
                    break
                if not getattr(self.body, 'armed', False):
                    self.why = 'disarmed'
                    break
                if hasattr(self.body, 'manual') and self.body.manual():
                    self.why = 'joystick took over'
                    break
                if getattr(self.body, 'playing', None):
                    continue
                pts, pose = self._scan_pose()
                if pts is None:
                    self._cmd(0, 0)
                    if time.time() - quiet_t > 3:
                        self.why = 'lidar quiet'
                        break
                    continue
                quiet_t = time.time()
                self._visit(pose[0], pose[1])
                if last_xy is not None:
                    self.moved += math.hypot(pose[0] - last_xy[0], pose[1] - last_xy[1])
                last_xy = (pose[0], pose[1])
                now = time.time()

                front_cl = clearance(pts, 0.0)
                back_cl = clearance(pts, math.pi)
                # 1. something inside the margin in front: turn away, slide or back off; give up only when boxed in for long
                if front_cl < 0.05 and now >= self.escape_until:
                    rel = 1.0
                    if self.path:
                        wx, wy = waypoint(self.path, pose)
                        rel = (math.atan2(wy - pose[1], wx - pose[0]) - pose[2] + math.pi) % (2 * math.pi) - math.pi
                    if (self.path and self._slide_to(pts, rel)) or self._unblock(pts, pose, now, rel):
                        self.boxed_t = 0.0
                        if self.path is None or now - self.plan_t > 2.0:
                            self.path = None                        # re-plan from here next time round
                        continue
                    self._cmd(0, 0)
                    self.boxed_t = self.boxed_t or now
                    self.why = 'boxed in, waiting'
                    if now - self.boxed_t > BOXED_GIVE_UP:
                        self.why = 'boxed in (no way out for %d s)' % BOXED_GIVE_UP
                        break
                    continue
                self.boxed_t = 0.0
                if now < self.escape_until:                       # the stuck reflex: back off, then turn
                    if self.escape_dir < 0 and back_cl > 0.08:
                        self._cmd(-BACK_PCT, 0)
                    elif can_rotate(pts, 1 if self.escape_dir > 0 else -1):
                        self._turn(self.escape_dir, pose, now)
                    else:
                        self._cmd(0, 0)
                    continue

                # 2. plan: to the nearest frontier (or home), every 2 s, when the goal is reached, or when there is no path
                at_goal = self.target is not None and math.hypot(self.target[0] - pose[0], self.target[1] - pose[1]) < GOAL_NEAR
                if at_goal and self.phase == 'home':
                    self.why = 'map complete, back at the start'
                    break
                if self.path is None or at_goal or now - self.plan_t > 2.0:
                    self._cmd(0, 0) if self.path is None else None
                    path = self._plan(pose, now)
                    if path is None and self.left == -1:
                        # boxed in on the plan (something close all round): never "complete"; move by the reflexes
                        # (turn to the most open side, slide, back off) and plan again
                        h = self._choose(pts, pose)
                        if h is None or not self._unblock(pts, pose, now, h):
                            if h is not None and clearance(pts, h) > 0.15 and abs(h) < math.radians(30):
                                self._cmd(FWD_PCT * 0.8, 0)
                            elif h is not None and can_rotate(pts, 1 if h > 0 else -1):
                                self._turn(h, pose, now)
                            else:
                                self._cmd(0, 0)
                        if not getattr(self, '_trap_logged', False):
                            self.log('explore: boxed in on the map, moving by feel')
                            self._trap_logged = True
                        self.why = 'finding a way out'
                        continue
                    self._trap_logged = False
                    if path is None:
                        done_n += 1
                        if self.phase == 'explore' and done_n >= DONE_PLANS and self.moved > 1.0 or done_n >= DONE_PLANS * 5:
                            self.log('explore: no frontier left, %d spots skipped' % len(self.black))
                            try:
                                self.lidar.autosave(force=True)
                            except Exception:
                                pass
                            if self.phase == 'explore' and math.hypot(pose[0] - self.home[0], pose[1] - self.home[1]) > GOAL_NEAR:
                                self.phase, done_n, self.why = 'home', 0, 'map complete, going back'
                                continue
                            self.why = 'map complete' if self.phase == 'explore' else 'map complete (could not get back to the start)'
                            break
                        if self.phase == 'explore' and self.moved < 1.0:
                            h = self._choose(pts, pose)                     # very first seconds: nothing on the map yet
                            if h is not None and abs(h) < math.radians(25):
                                self._cmd(FWD_PCT * 0.8, 0)
                        self.why = 'looking for the next opening'
                        continue
                    done_n = 0
                if self.path is None:
                    continue
                if now > self.deadline:
                    self._give_up_goal('took too long')
                    continue
                self.why = 'mapping: to the next opening' if self.phase == 'explore' else 'map complete, going back'

                # 3. follow the path: turn on the spot when the turn is big (only with room to turn), else drive and steer
                wx, wy = waypoint(self.path, pose, pts=pts)
                rel = (math.atan2(wy - pose[1], wx - pose[0]) - pose[2] + math.pi) % (2 * math.pi) - math.pi
                if abs(rel) > math.radians(30):
                    sg = 1 if rel > 0 else -1
                    if abs(rel) > math.radians(120) and not (can_rotate(pts, sg, 90) or can_rotate(pts, -sg, 90)) \
                            and clearance(pts, rel) > 0.3:
                        self._slide_to(pts, rel)                    # the way is behind and there is no room to turn round: back up
                        self.why += ' (backing up, no room to turn)'
                    elif can_rotate(pts, sg) or can_rotate(pts, -sg):
                        self._turn(rel if can_rotate(pts, sg) else -sg * 1.0, pose, now)
                        self.stuck_xy = None
                    elif self._slide_to(pts, rel):                  # tight spot (a doorway): no room to turn, so slide
                        self.why += ' (sliding, no room to turn)'
                    elif not self._unblock(pts, pose, now, rel):
                        self._cmd(0, 0)
                    continue
                self.turn_ref, self.turn_pct = None, TURN_PCT
                cl = clearance(pts, rel)
                if cl < 0.08:                                      # someone stepped into the way: slide round it, or wait
                    if self._slide_to(pts, rel + (0.6 if clearance(pts, rel + 0.6) > clearance(pts, rel - 0.6) else -0.6)):
                        self.why = 'going round something'
                    else:
                        self._cmd(0, 0)
                        self.why = 'something in the way'
                    self.blocked_t = getattr(self, 'blocked_t', 0) or now
                    if now - self.blocked_t > 6:
                        self.blocked_t = 0
                        self._give_up_goal('blocked')
                    continue
                self.blocked_t = 0
                vy = max(FWD_PCT * 0.8, min(FWD_MAX_PCT, FWD_PCT + 20 * (cl - 0.5)))
                if cl < 0.4 or abs(rel) > math.radians(15):
                    vy = FWD_PCT * 0.8
                w = max(-20, min(20, -math.degrees(rel) * 0.8))
                self._cmd(vy, w)
                # 4. wheels turning but no progress for 3 s: back off and turn away, re-plan; twice: skip this goal
                if self.stuck_xy is None:
                    self.stuck_xy, self.stuck_t = (pose[0], pose[1]), now
                elif now - self.stuck_t > 3.0:
                    if math.hypot(pose[0] - self.stuck_xy[0], pose[1] - self.stuck_xy[1]) < 0.05:
                        self.escape_until, self.escape_dir = now + 1.0, -1.0
                        self.goal_stuck += 1
                        self.log('explore: stuck, backing off')
                        if self.goal_stuck >= 2:
                            self._give_up_goal('stuck twice')
                        else:
                            self.path = None
                    self.stuck_xy, self.stuck_t = (pose[0], pose[1]), now
        except Exception as e:
            self.why = 'error: %s' % str(e)[:80]
        finally:
            try:
                self.body.drive(0, 0, 0, src='explore', ttl=0.1)
            except Exception:
                pass
            self.lidar.exploring = False
            self.on = False
            self.path = None
            self.log('explore ended: ' + self.why)
