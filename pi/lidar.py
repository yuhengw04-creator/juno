#!/usr/bin/env python3
"""Juno lidar: reads the RPLIDAR C1 under the belly, keeps the latest scan, and builds a 2D map as the dog moves.
No odometry: each new scan is matched against the map built so far (a small search over x, y and turn).
The IMU heading, when there is one, is used as the starting guess for the turn.
  python3 lidar.py [port]      print scan rate and the nearest point in front, for 10 s
Settings in lidar_calib.json next to this file: yaw (deg) and flip (the C1 hangs upside down under the belly, so its angles may run the other way)."""
import glob, json, math, os, sys, threading, time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
CALIB = os.path.join(HERE, 'lidar_calib.json')
BAUD = 460800
RES = 0.05                  # map cell, m
SIZE = 400                  # cells per side: 20 m x 20 m, the dog starts in the middle
MIN_R, MAX_R = 0.12, 10.0   # ranges kept, m
SELF_R = 0.5                # returns closer than this in a "self" direction are the dog's own legs and wheels
FRONT_DEG = 15              # front distance: nearest point within +-15 degrees of straight ahead
MAP_DIR = os.path.join(HERE, 'maps')   # saved places: <name>.npz (the map) + <name>.json (when, how big)
RECOG_MIN = 0.65            # a saved map counts as "this place" when at least this share of a scan lands on it
FREE_R = 6.0                # beams carve free space up to this far (m); beyond, the map stays "unknown"
AUTOSAVE_S = 20             # while the map grows, it is saved this often (a new map gets a name like "Map 12-06 14h30")
TRASH = os.path.join(MAP_DIR, '.trash')   # deleted maps go here, not away


def find_port():
    for p in sorted(glob.glob('/dev/serial/by-id/*')):
        n = os.path.basename(p).lower()
        if 'cp210' in n or 'silicon_labs' in n or '10c4' in n:
            return p
    return None


def load_calib():
    try:
        with open(CALIB) as f:
            c = json.load(f)
    except (OSError, ValueError):
        c = {}
    return {'yaw': float(c.get('yaw', 0.0)), 'flip': bool(c.get('flip', False))}


def save_calib(c):
    tmp = CALIB + '.tmp'
    with open(tmp, 'w') as f:
        json.dump(c, f)
    os.replace(tmp, CALIB)


def parse_nodes(buf):
    """standard-scan nodes (5 bytes). Returns (list of (start, angle_deg, dist_m)), bytes left over. Skips bytes until the check bits line up."""
    out, i, n = [], 0, len(buf)
    while i + 5 <= n:
        b0, b1 = buf[i], buf[i + 1]
        s, ns = b0 & 1, (b0 >> 1) & 1
        if s == ns or not (b1 & 1):
            i += 1
            continue
        ang = ((buf[i + 2] << 7) | (b1 >> 1)) / 64.0
        dist = ((buf[i + 4] << 8) | buf[i + 3]) / 4000.0
        if ang <= 360.0:
            out.append((s, ang, dist))
        i += 5
    return out, buf[i:]


class Mapper:
    """occupancy counts on a grid, and the dog's pose found by matching each scan to it"""

    def __init__(self):
        self.reset()

    def reset(self):
        self.hits = np.zeros((SIZE, SIZE), np.uint16)
        self.free = np.zeros((SIZE, SIZE), np.uint8)   # how often a beam passed through each cell: known floor
        self.pose = np.zeros(3)          # x, y (m, from the start), heading (rad, left positive)
        self.last_ins = None
        self.trail = [(0.0, 0.0)]
        self.version, self.inserted, self.quality = 0, 0, 1.0
        self.imu0 = None

    def cells(self, pts, pose):
        c, s = math.cos(pose[2]), math.sin(pose[2])
        x = pose[0] + c * pts[:, 0] - s * pts[:, 1]
        y = pose[1] + s * pts[:, 0] + c * pts[:, 1]
        return (np.floor(x / RES).astype(np.int32) + SIZE // 2, np.floor(y / RES).astype(np.int32) + SIZE // 2)

    def _search(self, pts, x0, y0, ths, span, step):
        """best (score, x, y, th) over a square of translations around (x0, y0) and the given headings"""
        offs = np.arange(-span, span + step / 2, step)
        dx, dy = [a.ravel() for a in np.meshgrid(offs, offs)]
        score = np.minimum(self.hits, 6).astype(np.float32)
        best = (-1.0, x0, y0, ths[0])
        for th in ths:
            c, s = math.cos(th), math.sin(th)
            px = c * pts[:, 0] - s * pts[:, 1]
            py = s * pts[:, 0] + c * pts[:, 1]
            ix = np.floor((x0 + dx[:, None] + px[None, :]) / RES).astype(np.int32) + SIZE // 2
            iy = np.floor((y0 + dy[:, None] + py[None, :]) / RES).astype(np.int32) + SIZE // 2
            ok = (ix >= 0) & (ix < SIZE) & (iy >= 0) & (iy < SIZE)
            v = np.where(ok, score[np.clip(iy, 0, SIZE - 1), np.clip(ix, 0, SIZE - 1)], 0).sum(1)
            k = int(v.argmax())
            if v[k] > best[0]:
                best = (float(v[k]), x0 + dx[k], y0 + dy[k], th)
        return best

    def add(self, pts, imu_heading=None):
        """pts: Nx2 in the dog's frame (x forward, y left), m. Updates the pose, and the map when the dog has moved."""
        if len(pts) < 30:
            return
        if len(pts) > 360:                                     # thin out for speed
            pts = pts[np.linspace(0, len(pts) - 1, 360).astype(int)]
        x, y, th = self.pose
        if self.inserted >= 3:
            if imu_heading is not None and self.imu0 is not None:
                guess = self.imu0 - math.radians(imu_heading)      # BNO055 heading grows clockwise; ours grows to the left
                d = (guess - th + math.pi) % (2 * math.pi) - math.pi
                th_c, ths = th + d, np.radians(np.arange(-3, 3.1, 1.5))
            else:
                th_c, ths = th, np.radians(np.arange(-10, 10.1, 2.0))
            sc, x1, y1, t1 = self._search(pts, x, y, th_c + ths, 0.24, 0.04)
            sc, x2, y2, t2 = self._search(pts, x1, y1, t1 + np.radians(np.arange(-1.5, 1.6, 0.5)), 0.04, 0.01)
            self.quality = sc / (6.0 * len(pts))
            if self.quality < 0.12:                             # lost: keep the old pose, do not draw this scan into the map
                return
            self.pose = np.array([x2, y2, t2])
        elif imu_heading is not None and self.imu0 is None:
            self.imu0 = math.radians(imu_heading)
        moved = self.last_ins is None or np.hypot(*(self.pose[:2] - self.last_ins[:2])) > 0.05 or \
            abs((self.pose[2] - self.last_ins[2] + math.pi) % (2 * math.pi) - math.pi) > math.radians(2)
        if moved or self.inserted < 3:
            self.insert(pts, self.pose)

    def insert(self, pts, pose):
        """draw a scan into the map at a known pose: its end points as walls, the cells the beams crossed as free floor"""
        self.pose = np.asarray(pose, float).copy()
        ix, iy = self.cells(pts, self.pose)
        ok = (ix >= 0) & (ix < SIZE) & (iy >= 0) & (iy < SIZE)
        np.add.at(self.hits, (iy[ok], ix[ok]), 1)
        np.minimum(self.hits, 60, out=self.hits)
        self._carve(pts)
        self.last_ins = self.pose.copy()
        self.inserted += 1
        self.version += 1
        t = self.trail[-1]
        if math.hypot(self.pose[0] - t[0], self.pose[1] - t[1]) > 0.05:
            self.trail.append((float(self.pose[0]), float(self.pose[1])))
            self.trail = self.trail[-2000:]

    def _carve(self, pts):
        """cells between the dog and each return (or FREE_R) are floor: the same idea as a robot vacuum's grey area"""
        if len(pts) > 360:
            pts = pts[np.linspace(0, len(pts) - 1, 360).astype(int)]
        r = np.minimum(np.hypot(pts[:, 0], pts[:, 1]), FREE_R)
        a = np.arctan2(pts[:, 1], pts[:, 0]) + self.pose[2]
        steps = np.arange(0.0, FREE_R, RES * 0.7)
        keep = steps[None, :] < (r[:, None] - RES)
        X = self.pose[0] + np.cos(a)[:, None] * steps[None, :]
        Y = self.pose[1] + np.sin(a)[:, None] * steps[None, :]
        ix = np.floor(X[keep] / RES).astype(np.int32) + SIZE // 2
        iy = np.floor(Y[keep] / RES).astype(np.int32) + SIZE // 2
        ok = (ix >= 0) & (ix < SIZE) & (iy >= 0) & (iy < SIZE)
        flat = np.unique(iy[ok] * SIZE + ix[ok])
        f = self.free.ravel()
        f[flat] = np.minimum(f[flat].astype(np.int16) + 1, 30).astype(np.uint8)

    def grid10(self):
        """the map at 10 cm for planning and drawing: 0 unknown, 1 floor, 2 wall"""
        return grid10(self.hits, self.free)

    def points(self, min_hits=3):
        iy, ix = np.nonzero((self.hits >= min_hits) & occupied(self.hits, self.free))
        return ((ix - SIZE // 2) * RES + RES / 2), ((iy - SIZE // 2) * RES + RES / 2)


def occupied(hits, free):
    """a wall: hit at least twice, and not crossed by beams much more often than hit (a person who walked past is
    hit a few times, then seen through many times, so they fade out of the map)"""
    return (hits >= 2) & (hits.astype(np.int32) * 2 >= free)


def grid10(hits, free):
    occ = occupied(hits, free).reshape(SIZE // 2, 2, SIZE // 2, 2).any(axis=(1, 3))
    fr = (free >= 2).reshape(SIZE // 2, 2, SIZE // 2, 2).any(axis=(1, 3))
    g = np.zeros((SIZE // 2, SIZE // 2), np.uint8)
    g[fr] = 1
    g[occ] = 2
    return g


def encode_grid(g):
    """the known part of a 10 cm grid for the page: bounding box and the cells as a base64 string (one byte each)"""
    import base64
    iy, ix = np.nonzero(g)
    if not len(ix):
        return None
    y0, y1, x0, x1 = int(iy.min()), int(iy.max()) + 1, int(ix.min()), int(ix.max()) + 1
    sub = np.ascontiguousarray(g[y0:y1, x0:x1])
    h = SIZE // 4                                     # the 10 cm grid's middle: where the map starts
    return {'x0': round((x0 - h) * 0.1, 2), 'y0': round((y0 - h) * 0.1, 2), 'w': x1 - x0, 'h': y1 - y0, 'res': 0.1,
            'data': base64.b64encode(sub.tobytes()).decode()}


def thumb_points(hits):
    """walls at 20 cm, in dm, for the little picture in the map list"""
    occ = (hits >= 2).reshape(SIZE // 4, 4, SIZE // 4, 4).any(axis=(1, 3))
    iy, ix = np.nonzero(occ)
    if len(ix) > 1500:
        k = np.linspace(0, len(ix) - 1, 1500).astype(int)
        iy, ix = iy[k], ix[k]
    return [int(v) for t in zip((ix - SIZE // 8) * 2 + 1, (iy - SIZE // 8) * 2 + 1) for v in t]


def safe_name(name):
    name = ''.join(c for c in str(name).strip() if c.isalnum() or c in ' -_' or ord(c) > 0x2e80)[:40].strip()
    return name


def read_meta(name):
    try:
        with open(os.path.join(MAP_DIR, safe_name(name) + '.json')) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def write_meta(name, meta):
    path = os.path.join(MAP_DIR, safe_name(name) + '.json')
    with open(path + '.tmp', 'w') as f:
        json.dump(meta, f, ensure_ascii=False)
    os.replace(path + '.tmp', path)


def list_places():
    out = []
    try:
        for f in sorted(os.listdir(MAP_DIR)):
            if f.endswith('.json') and not f.startswith('.'):
                try:
                    with open(os.path.join(MAP_DIR, f)) as fh:
                        out.append(json.load(fh))
                except (OSError, ValueError):
                    pass
    except OSError:
        pass
    return sorted(out, key=lambda m: -m.get('saved', 0))


def dilate(a):
    """3x3 max: a scan a few cm off still scores, so the first coarse search can use big steps"""
    b = a.copy()
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            if dx or dy:
                np.maximum(b, np.roll(np.roll(a, dy, 0), dx, 1), out=b)
    return b


def localize(hits, pts):
    """where is the dog on this saved map? Brute force over the mapped area (15 cm, 8 degrees), then the fine search.
    Returns (quality 0..1, pose)"""
    if len(pts) > 150:
        pts = pts[np.linspace(0, len(pts) - 1, 150).astype(int)]
    iy, ix = np.nonzero(hits >= 2)
    if len(ix) < 30:
        return 0.0, np.zeros(3)
    sc = np.minimum(dilate(np.minimum(hits, 6)), 6).astype(np.float32)
    x0, x1 = (ix.min() - SIZE // 2) * RES, (ix.max() - SIZE // 2) * RES
    y0, y1 = (iy.min() - SIZE // 2) * RES, (iy.max() - SIZE // 2) * RES
    gx, gy = np.meshgrid(np.arange(x0, x1, 0.15), np.arange(y0, y1, 0.15))
    gx, gy = gx.ravel(), gy.ravel()
    cand = []
    for th in np.radians(np.arange(0, 360, 8)):
        c, s_ = math.cos(th), math.sin(th)
        px, py = c * pts[:, 0] - s_ * pts[:, 1], s_ * pts[:, 0] + c * pts[:, 1]
        for a in range(0, len(gx), 2000):
            X = np.floor((gx[a:a + 2000, None] + px[None, :]) / RES).astype(np.int32) + SIZE // 2
            Y = np.floor((gy[a:a + 2000, None] + py[None, :]) / RES).astype(np.int32) + SIZE // 2
            ok = (X >= 0) & (X < SIZE) & (Y >= 0) & (Y < SIZE)
            v = np.where(ok, sc[np.clip(Y, 0, SIZE - 1), np.clip(X, 0, SIZE - 1)], 0).sum(1)
            k = int(v.argmax())
            cand.append((float(v[k]), gx[a + k], gy[a + k], th))
    cand.sort(key=lambda t: -t[0])
    m = Mapper()
    m.hits = hits
    best = (0.0, np.zeros(3))
    for _, x, y, th in cand[:6]:
        _, x1_, y1_, t1 = m._search(pts, x, y, th + np.radians(np.arange(-6, 6.1, 2.0)), 0.16, 0.04)
        sc2, x2, y2, t2 = m._search(pts, x1_, y1_, t1 + np.radians(np.arange(-1.5, 1.6, 0.5)), 0.04, 0.01)
        pose = np.array([x2, y2, t2])
        good, through = verify(hits, pts, pose)
        q = min(sc2 / (6.0 * len(pts)), good) * max(0.0, 1.0 - 3.0 * through)   # beams through a mapped wall: probably another room
        if q > best[0]:
            best = (q, pose)
    return best


def verify(hits, pts, pose):
    """does the saved map agree with this scan, beam by beam? Casts rays through the map from the pose.
    Returns (share of beams that end within 20 cm of the map, share that pass through a wall the map has)"""
    if len(pts) > 120:
        pts = pts[np.linspace(0, len(pts) - 1, 120).astype(int)]
    r = np.hypot(pts[:, 0], pts[:, 1])
    a = np.arctan2(pts[:, 1], pts[:, 0]) + pose[2]
    steps = np.arange(0.1, MAX_R, RES / 2)
    X = np.floor((pose[0] + np.cos(a)[:, None] * steps[None, :]) / RES).astype(np.int32) + SIZE // 2
    Y = np.floor((pose[1] + np.sin(a)[:, None] * steps[None, :]) / RES).astype(np.int32) + SIZE // 2
    ok = (X >= 0) & (X < SIZE) & (Y >= 0) & (Y < SIZE)
    occ = ok & (hits[np.clip(Y, 0, SIZE - 1), np.clip(X, 0, SIZE - 1)] >= 2)
    first = np.where(occ.any(1), steps[occ.argmax(1)], np.inf)
    good = np.abs(first - r) < 0.2
    through = first < r - 0.3
    return float(good.mean()), float(through.mean())


class Lidar:
    def __init__(self, port=None, imu=None, imu_lock=None):
        self.port = port or find_port()
        self.imu, self.imu_lock = imu, imu_lock or threading.Lock()
        self.calib = load_calib()
        self.map = Mapper()
        self.lock = threading.Lock()
        self.scan = None                 # Nx2 dog frame, m (self-hits removed)
        self.scan_t, self.hz, self.why, self.ok = 0.0, 0.0, '', False
        self.self_count = np.zeros(360)  # how often each degree has a return closer than SELF_R (the dog's own legs)
        self.self_n = 0
        self.self_mask = np.zeros(360, bool)
        self.running = True
        self.place, self.recog = None, 'waiting'     # the saved map in use, and how finding it went
        self.labels, self.saved_t = [], 0            # named spots on the map in use; when it was last saved
        self.exploring, self.recog_busy = False, False
        self._auto_t, self._saved_version = time.time(), -1
        self._recog_t0, self._recog_last = time.time(), time.time()
        self._grid_cache = (-1, None, 0.0)
        if not self.port:
            self.why = 'no lidar found (CP210x adapter)'
            return
        threading.Thread(target=self._loop, daemon=True).start()
        threading.Thread(target=self._autosave_loop, daemon=True).start()

    # ---- reading
    def _open(self):
        import serial
        s = serial.Serial(self.port, BAUD, timeout=0.2)
        s.dtr = False
        s.write(b'\xa5\x25')
        time.sleep(0.05)
        s.reset_input_buffer()
        s.write(b'\xa5\x20')
        head = s.read(7)
        if len(head) < 7 or head[0] != 0xA5 or head[1] != 0x5A:
            s.close()
            raise RuntimeError('lidar did not start a scan (reply %s)' % head.hex())
        return s

    def _loop(self):
        while self.running:
            try:
                s = self._open()
            except Exception as e:
                self.ok, self.why = False, str(e)[:120]
                time.sleep(2)
                continue
            self.ok, self.why = True, ''
            buf, cur, last, times = b'', [], time.time(), []
            try:
                while self.running:
                    data = s.read(1000)
                    if not data:
                        if time.time() - last > 6:                   # the motor takes about 2 s to spin up
                            raise RuntimeError('lidar stopped sending')
                        continue
                    buf += data
                    nodes, buf = parse_nodes(buf)
                    for st, ang, dist in nodes:
                        if st and cur:
                            now = time.time()
                            times = (times + [now])[-10:]
                            if len(times) > 1:
                                self.hz = (len(times) - 1) / (times[-1] - times[0])
                            last = now
                            self._finish(cur)
                            cur = []
                        if dist > 0:
                            cur.append((ang, dist))
            except Exception as e:
                self.ok, self.why = False, str(e)[:120]
            finally:
                try:
                    s.write(b'\xa5\x25')
                    s.close()
                except Exception:
                    pass
            time.sleep(1)

    def _finish(self, nodes):
        a = np.array(nodes)
        if len(a) < 20:
            return
        ang, r = a[:, 0], a[:, 1]
        keep = (r > MIN_R) & (r < MAX_R)
        ang, r = ang[keep], r[keep]
        deg = ang.astype(int) % 360
        if self.self_n < 40:                                   # first 4 s: learn which directions the legs block
            near = np.zeros(360)
            near[deg[r < SELF_R]] = 1
            self.self_count += near
            self.self_n += 1
            if self.self_n == 40:
                m = self.self_count >= 28
                self.self_mask = m | np.roll(m, 1) | np.roll(m, -1)
                threading.Thread(target=self.recognize, daemon=True).start()
        keep = ~(self.self_mask[deg] & (r < SELF_R))
        ang, r = ang[keep], r[keep]
        c = self.calib
        th = np.radians((ang if c['flip'] else -ang) + c['yaw'])   # dog frame, angle to the left of straight ahead
        pts = np.stack([r * np.cos(th), r * np.sin(th)], 1)
        heading = None
        if self.imu is not None:
            try:
                with self.imu_lock:
                    heading = self.imu.read()['heading']
            except Exception:
                heading = None
        # for the map: nothing from inside the dog's own footprint (legs, wheels, the handler's hand on the tail),
        # and nothing at all while it is still learning where its legs are (those returns would become walls under it)
        inside = (pts[:, 0] < 0.36) & (pts[:, 0] > -0.30) & (np.abs(pts[:, 1]) < 0.25)
        with self.lock:
            self.scan, self.scan_t = pts, time.time()
            if self.self_n >= 40:
                self.map.add(pts[~inside], heading)

    # ---- for the page
    def front(self):
        """nearest point straight ahead (m), or None when there is no fresh scan"""
        with self.lock:
            p = self.scan
            fresh = p is not None and time.time() - self.scan_t < 1.0
        if not fresh:
            return None
        ang = np.degrees(np.arctan2(p[:, 1], p[:, 0]))
        f = p[np.abs(ang) < FRONT_DEG]
        return float(np.hypot(f[:, 0], f[:, 1]).min()) if len(f) else float('inf')

    def state(self, map_since=-1):
        with self.lock:
            p = self.scan
            fresh = p is not None and time.time() - self.scan_t < 1.0
            m = self.map
            out = {'ok': self.ok and fresh, 'why': self.why or ('' if fresh else 'no scan yet'), 'hz': round(self.hz, 1),
                   'pose': [round(float(m.pose[0]), 3), round(float(m.pose[1]), 3), round(math.degrees(m.pose[2]), 1)],
                   'quality': round(m.quality, 2), 'map_version': m.version, 'calib': self.calib,
                   'learning_self': self.self_n < 40, 'place': self.place, 'recog': self.recog,
                   'saved_t': self.saved_t, 'labels': self.labels,
                   'places': [{'name': p.get('name'), 'saved': p.get('saved'), 'cells': p.get('cells'), 'auto': p.get('auto', False),
                               'labels': len(p.get('labels') or [])} for p in list_places()]}
            out['scan'] = (np.round(p * 100).astype(int).ravel().tolist() if fresh else [])
            if map_since != m.version:
                xs, ys = m.points()
                out['map'] = np.round(np.stack([xs, ys], 1) * 100).astype(int).ravel().tolist()
                out['trail'] = [round(v * 100) for t in m.trail[-600:] for v in t]
                if self._grid_cache[0] != m.version and time.time() - self._grid_cache[2] > 0.8:
                    self._grid_cache = (m.version, encode_grid(m.grid10()), time.time())
                out['grid'] = self._grid_cache[1]
        f = self.front()
        out['front_m'] = None if f is None else (None if f == float('inf') else round(f, 2))
        return out

    def reset_map(self):
        """start a new map (the old one stays in the list if it was saved)"""
        with self.lock:
            self.map.reset()
        self.place, self.recog, self.labels, self.saved_t = None, 'new map', [], 0
        self._recog_t0 = time.time()
        return True, ''

    def set_dir(self, which):
        """the handler puts a box about 30-80 cm away, straight ahead ('front') or on the dog's left ('left'); the nearest return there sets yaw / flip"""
        with self.lock:
            p = self.scan
        if p is None:
            return False, 'no scan'
        r = np.hypot(p[:, 0], p[:, 1])
        k = (r > 0.2) & (r < 1.2)
        if not k.any():
            return False, 'nothing between 20 cm and 1.2 m'
        j = np.flatnonzero(k)[int(r[k].argmin())]
        a = math.degrees(math.atan2(p[j, 1], p[j, 0]))       # where it is now, in the dog frame
        c = dict(self.calib)
        if which == 'front':
            c['yaw'] = (c['yaw'] - a + 180) % 360 - 180
        elif which == 'left':
            if a < 0:                                           # it shows on the right: the angles run the other way
                c['flip'] = not c['flip']
                c['yaw'] = (-c['yaw']) % 360
                c['yaw'] = (c['yaw'] + 180) % 360 - 180
        else:
            return False, 'which'
        save_calib(c)
        with self.lock:
            self.calib = c
            self.map.reset()
        self.place, self.recog, self.labels, self.saved_t = None, 'new map', [], 0
        return True, ''

    # ---- the map library (like a robot vacuum's: several maps, each with named spots)
    def _cells_moved(self):
        with self.lock:
            m = self.map
            cells = int((m.hits >= 2).sum())
            tr = m.trail
            moved = sum(math.hypot(tr[i + 1][0] - tr[i][0], tr[i + 1][1] - tr[i][1]) for i in range(len(tr) - 1))
        return cells, moved

    def save(self, name, auto=False):
        """save the map that is being built, under a name. Keeps the map's labels. auto: an automatic save"""
        name = safe_name(name)
        if not name:
            return False, 'give the map a name'
        with self.lock:
            hits, free = self.map.hits.copy(), self.map.free.copy()
        cells = int((hits >= 2).sum())
        if cells < 50:
            return False, 'the map is still almost empty: drive around first'
        os.makedirs(MAP_DIR, exist_ok=True)
        old = read_meta(name) or {}
        if self.place and self.place != name:              # saving the current map under a new name: it is a copy
            old = {'labels': list(self.labels)}
        base = os.path.join(MAP_DIR, name)
        np.savez_compressed(base + '.npz', hits=hits, free=free)
        meta = {'name': name, 'saved': int(time.time()), 'created': old.get('created', int(time.time())), 'cells': cells,
                'calib': self.calib, 'labels': self.labels if self.place in (None, name) else old.get('labels', []),
                'auto': bool(auto and old.get('auto', True)), 'thumb': thumb_points(hits)}
        write_meta(name, meta)
        self.place, self.labels, self.saved_t = name, meta['labels'], meta['saved']
        self._saved_version = self.map.version
        return True, ''

    def autosave(self, force=False):
        """save the growing map every AUTOSAVE_S s, so no map is lost; a new one gets a name from the clock"""
        if not force and time.time() - self._auto_t < AUTOSAVE_S:
            return False, 'not yet'
        self._auto_t = time.time()
        if self.map.version == self._saved_version or self.map.quality < 0.3:
            return False, 'nothing new'
        cells, moved = self._cells_moved()
        if cells < 150 or (moved < 0.5 and not self.place):
            return False, 'too small'
        name = self.place or time.strftime('Map %m-%d %Hh%M')
        return self.save(name, auto=not self.place)

    def _autosave_loop(self):
        while self.running:
            time.sleep(5)
            try:
                if self.recog_busy:
                    continue
                self.autosave()
                if self.place is None and not self.exploring and list_places() and time.time() - self._recog_t0 < 180 \
                        and time.time() - self._recog_last > 15:
                    self._recog_last = time.time()
                    self.recognize(use_map=True, quiet=True)   # keep trying for 3 min: a place is easier to know after a few metres
            except Exception as e:
                self.why = 'autosave: %s' % str(e)[:80]

    def view(self, name):
        """a saved map for the page, without moving the dog onto it (no matching needed)"""
        name = safe_name(name)
        meta = read_meta(name)
        try:
            z = np.load(os.path.join(MAP_DIR, name + '.npz'))
            hits = z['hits'].astype(np.uint16)
            free = z['free'] if 'free' in z.files else np.zeros_like(hits, np.uint8)
        except (OSError, KeyError, ValueError):
            return None
        occ = (hits >= 3) & occupied(hits, free)
        iy, ix = np.nonzero(occ)
        pts = np.stack([(ix - SIZE // 2) * RES + RES / 2, (iy - SIZE // 2) * RES + RES / 2], 1)
        return {'name': name, 'meta': {k: v for k, v in (meta or {}).items() if k != 'thumb'}, 'labels': (meta or {}).get('labels', []),
                'map': np.round(pts * 100).astype(int).ravel().tolist(), 'grid': encode_grid(grid10(hits, free)),
                'current': name == self.place}

    def rename(self, old, new):
        old, new = safe_name(old), safe_name(new)
        if not new:
            return False, 'give the map a name'
        if read_meta(new):
            return False, 'there is already a map called ' + new
        meta = read_meta(old)
        if not meta:
            return False, 'no map called ' + old
        os.replace(os.path.join(MAP_DIR, old + '.npz'), os.path.join(MAP_DIR, new + '.npz'))
        meta['name'], meta['auto'] = new, False
        write_meta(new, meta)
        os.remove(os.path.join(MAP_DIR, old + '.json'))
        if self.place == old:
            self.place = new
        return True, ''

    def delete(self, name):
        """move a saved map to maps/.trash (it can be put back by hand)"""
        name = safe_name(name)
        if not read_meta(name):
            return False, 'no map called ' + name
        os.makedirs(TRASH, exist_ok=True)
        stamp = time.strftime('%Y%m%d-%H%M%S')
        for ext in ('.npz', '.json'):
            src = os.path.join(MAP_DIR, name + ext)
            if os.path.exists(src):
                os.replace(src, os.path.join(TRASH, '%s %s%s' % (name, stamp, ext)))
        if self.place == name:
            self.place, self.labels, self.saved_t = None, [], 0
        return True, ''

    def label(self, op, map_name=None, lid=None, name=None, x=None, y=None):
        """named spots on a map ("Kitchen", "Door to 214"): add / move / rename / del. map_name None: the map in use"""
        cur = map_name in (None, '', self.place)
        if cur and not self.place:                      # the map in use has not been saved yet: save it first
            ok, why = self.autosave(force=True)
            if not self.place:
                return False, 'the map is too small to label yet: drive around first'
        mname = self.place if cur else safe_name(map_name)
        meta = read_meta(mname)
        if not meta:
            return False, 'no map called %s' % mname
        labels = list(meta.get('labels') or [])
        if op == 'add':
            nm = str(name or '').strip()[:30]
            if not nm:
                return False, 'give the spot a name'
            try:
                x, y = round(float(x), 2), round(float(y), 2)
            except (TypeError, ValueError):
                if not cur:
                    return False, 'where?'
                x, y = round(float(self.map.pose[0]), 2), round(float(self.map.pose[1]), 2)   # no position: where the dog is
            lid = 'l' + os.urandom(4).hex()
            labels.append({'id': lid, 'name': nm, 'x': x, 'y': y})
        else:
            hit = [l for l in labels if l.get('id') == lid]
            if not hit:
                return False, 'no such label'
            if op == 'del':
                labels = [l for l in labels if l.get('id') != lid]
            elif op == 'move':
                hit[0]['x'], hit[0]['y'] = round(float(x), 2), round(float(y), 2)
            elif op == 'rename':
                nm = str(name or '').strip()[:30]
                if not nm:
                    return False, 'give the spot a name'
                hit[0]['name'] = nm
            else:
                return False, 'op: add, move, rename or del'
        meta['labels'] = labels
        write_meta(mname, meta)
        if mname == self.place:
            self.labels = labels
        return True, ''

    def _scan_now(self):
        with self.lock:
            p = self.scan
            fresh = p is not None and time.time() - self.scan_t < 1.0
        return p if fresh else None

    def _map_as_scan(self):
        """the map built since the start, seen from where the dog is now, as one big 'scan' (up to 5 m around).
        Matching this against a saved map uses everything the dog has seen, not just one turn of the lidar."""
        with self.lock:
            m = self.map
            xs, ys = m.points()
            pose = m.pose.copy()
        dx, dy = xs - pose[0], ys - pose[1]
        k = np.hypot(dx, dy) < 5.0
        c, s = math.cos(-pose[2]), math.sin(-pose[2])
        pts = np.stack([c * dx[k] - s * dy[k], s * dx[k] + c * dy[k]], 1)
        return pts if len(pts) >= 30 else None

    def load(self, name, pts=None, q_min=0.4):
        """use a saved map: put it back and find the dog on it (matching, see localize())"""
        name = safe_name(name)
        try:
            z = np.load(os.path.join(MAP_DIR, name + '.npz'))
            hits = z['hits'].astype(np.uint16)
            free = z['free'].astype(np.uint8) if 'free' in z.files else np.zeros_like(hits, np.uint8)
        except (OSError, KeyError, ValueError):
            return False, 'no saved map called ' + name
        pts = self._scan_now() if pts is None else pts
        if pts is None:
            return False, 'no scan'
        self.recog = 'finding the dog on ' + name
        q, pose = localize(hits, pts)
        if q < q_min:                                      # loading by hand: the handler says this is the place, so a weaker match is enough
            self.recog = 'could not find the dog on %s (%d%%)' % (name, round(q * 100))
            return False, self.recog
        with self.lock:
            m = Mapper()
            m.hits, m.free, m.pose, m.last_ins, m.inserted, m.quality = hits, free, pose, pose.copy(), 3, q
            m.trail, m.version = [(float(pose[0]), float(pose[1]))], self.map.version + 1
            m.imu0 = None
            self.map = m
        meta = read_meta(name) or {}
        self.place, self.labels, self.saved_t = name, meta.get('labels', []), meta.get('saved', 0)
        self._saved_version = self.map.version
        self.recog = 'on %s (%d%% match)' % (name, round(q * 100))
        return True, ''

    def recognize(self, use_map=False, quiet=False):
        """is this one of the saved maps? Matches the current scan (or, use_map, everything seen so far) against each.
        Takes the best one when it is good enough, else carries on with a new map."""
        places = list_places()
        if not places:
            self.recog = 'new map (nothing saved yet)'
            return False, 'nothing saved'
        self.recog_busy = True
        try:
            time.sleep(0.5)
            scans = [p for p in (self._scan_now(), self._map_as_scan() if use_map else None) if p is not None]
            if not scans:
                self.recog = 'no scan'
                return False, 'no scan'
            if not quiet:
                self.recog = 'looking at %d saved maps…' % len(places)
            best = (0.0, None, None)
            for p in places:
                try:
                    hits = np.load(os.path.join(MAP_DIR, p['name'] + '.npz'))['hits'].astype(np.uint16)
                except (OSError, KeyError, ValueError):
                    continue
                for pts in scans:                       # this turn of the lidar, and everything seen so far
                    q, _ = localize(hits, pts)
                    if q > best[0]:
                        best = (q, p['name'], pts)
            pts = best[2]
            if best[1] and best[0] >= RECOG_MIN:
                return self.load(best[1], pts, q_min=RECOG_MIN)
            self.place, self.recog = None, 'new map' + (' (closest: %s, %d%%)' % (best[1], round(best[0] * 100)) if best[1] else '')
            return False, 'no match'
        finally:
            self.recog_busy = False

    def close(self):
        self.running = False


if __name__ == '__main__':
    L = Lidar(sys.argv[1] if len(sys.argv) > 1 else None)
    for _ in range(10):
        time.sleep(1)
        st = L.state()
        print('ok', st['ok'], st['why'], 'hz', st['hz'], 'points', len(st['scan']) // 2, 'front_m', st['front_m'], 'pose', st['pose'], 'q', st['quality'])
    L.close()
