#!/usr/bin/env python3
"""Juno's real body, for the Pi: 10 servos through the red board (URT-2), 4 wheels through the Mega, the IMU on the GPIO pins.

Nothing moves unless a command asks for it. Use it two ways:
  python3 body.py ports                 which USB devices were found (servo board / Mega / lidar)
  python3 body.py read                  servo positions, voltage, temperature. Read only, nothing moves
  python3 body.py imu [seconds]         IMU angles
  python3 body.py free                  servos go limp (only with the dog on a box: the legs drop)
  python3 body.py lock                  servos hold where they are now
  python3 body.py save-stand            the pose the legs are in now becomes "stand" (dog on a box, legs posed by hand)
  python3 body.py nudge ID [deg]        move one joint by a few degrees and back (default 8), to see which way it turns
  python3 body.py sign ID +1|-1         write down which way that joint turns
  python3 body.py stand [speed]         go to the stand pose
  python3 body.py play NAME [speed]     play a motion: greeting, refuse, dance (speed 0.1-1.0, default 0.3)
  python3 body.py wheels VX VY W [sec]  drive the wheels (-100..100) for a few seconds (default 1), then stop
or import it: brain.py uses Body().

Joint angles are the simulation's (radians, see juno_mjlab_head.xml):
  hip +   = the thigh swings back (toward the tail)      knee + = the shin swings back
  neck +  = the head turns to the dog's left              nod +  = the nose goes down
Servo IDs: 1 FL hip, 2 FL knee, 3 FR hip, 4 FR knee, 5 RL hip, 6 RL knee, 7 RR hip, 8 RR knee, 9 neck, 10 nod.
A servo position (0..4095 ticks) is: stand_ticks[id] + sign[id] * (angle - stand_angle[id]) * 4096 / 2pi.
stand_ticks and sign come from body_calib.json, which save-stand and sign write.
"""
import glob, json, math, os, select, sys, termios, threading, time

HERE = os.path.dirname(os.path.abspath(__file__))
CALIB_FILE = os.environ.get('JUNO_CALIB', os.path.join(HERE, 'body_calib.json'))
MOTION_DIR = os.path.join(HERE, 'motions')

IDS = list(range(1, 11))
NAMES = ['FL_hip', 'FL_knee', 'FR_hip', 'FR_knee', 'RL_hip', 'RL_knee', 'RR_hip', 'RR_knee', 'neck', 'nod']
LABELS = ['left front hip', 'left front knee', 'right front hip', 'right front knee', 'left rear hip', 'left rear knee', 'right rear hip', 'right rear knee', 'neck turn', 'head nod']
STAND = [0.43633, -0.87266, 0.43633, -0.87266, 0.57596, -0.7854, 0.57596, -0.7854, 0.0, 0.0]   # the motions' first frame
LIMITS = [(-45, 60), (-110, 20)] * 4 + [(-60, 60), (-45, 45)]                                     # degrees, as in the simulation
TPR = 4096 / (2 * math.pi)                                                                         # ticks per radian
RATE = 50                                                                                          # Hz while a motion plays

# STS3215 registers
R_TORQUE, R_ACC, R_GOAL, R_LOCK, R_POS, R_LOAD, R_VOLT, R_TEMP, R_MOVING = 40, 41, 42, 55, 56, 60, 62, 63, 66


def log(*a):
    print(*a, file=sys.stderr, flush=True)


# ---------------------------------------------------------------- serial ports (no extra library: plain termios)
def open_serial(path, baud):
    fd = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    a = termios.tcgetattr(fd)
    a[0] = 0                                                       # iflag: raw
    a[1] = 0                                                       # oflag
    a[2] = termios.CS8 | termios.CREAD | termios.CLOCAL           # cflag: 8N1
    a[3] = 0                                                       # lflag: raw
    sp = getattr(termios, 'B%d' % baud)
    a[4] = a[5] = sp
    a[6][termios.VMIN] = 0
    a[6][termios.VTIME] = 0
    termios.tcsetattr(fd, termios.TCSANOW, a)
    termios.tcflush(fd, termios.TCIOFLUSH)
    return fd


def find_ports():
    """by-id names: the red board is a CH343 'USB_Single_Serial'; the Mega is 'Arduino' (official) or a CH340 (clone); the lidar adapter is a CP210x"""
    out = {}
    for p in sorted(glob.glob('/dev/serial/by-id/*')):
        n = os.path.basename(p).lower()
        if 'single_serial' in n:
            out.setdefault('servo', p)
        elif 'cp210' in n or 'silicon_labs' in n or '10c4' in n:
            out.setdefault('lidar', p)
        elif 'arduino' in n or '2341' in n or '1a86' in n or 'ch340' in n or 'usb2.0-serial' in n or 'usb_serial' in n:
            out.setdefault('mega', p)
        else:
            out.setdefault('other', p)
    for k, env in (('servo', 'JUNO_SERVO_PORT'), ('mega', 'JUNO_MEGA_PORT')):
        if os.environ.get(env):
            out[k] = os.environ[env]
    return out


# ---------------------------------------------------------------- the servo bus (Feetech STS protocol, 1 Mbps)
class Bus:
    def __init__(self, path, baud=1_000_000):
        self.path, self.fd = path, open_serial(path, baud)
        self.lock = threading.Lock()
        self.buf = b''

    def close(self):
        try:
            os.close(self.fd)
        except OSError:
            pass

    @staticmethod
    def packet(sid, ins, params=()):
        body = [sid, len(params) + 2, ins] + list(params)
        return bytes([0xFF, 0xFF] + body + [(~sum(body)) & 0xFF])

    def _send(self, pkt):
        termios.tcflush(self.fd, termios.TCIFLUSH)
        self.buf = b''
        os.write(self.fd, pkt)

    def _reply(self, sid, sent, timeout=0.03):
        """the status packet from servo sid: (error, params) or None. Skips an echo of our own packet if the adapter echoes."""
        end = time.time() + timeout
        while True:
            i = self.buf.find(b'\xff\xff')
            while i >= 0 and len(self.buf) >= i + 4:
                ln = self.buf[i + 3]
                if len(self.buf) < i + 4 + ln:
                    break
                pkt = self.buf[i:i + 4 + ln]
                self.buf = self.buf[i + 4 + ln:]
                if pkt == sent:
                    i = self.buf.find(b'\xff\xff')
                    continue
                if pkt[2] == sid and ((~sum(pkt[2:-1])) & 0xFF) == pkt[-1]:
                    return pkt[4], pkt[5:-1]
                i = self.buf.find(b'\xff\xff')
            left = end - time.time()
            if left <= 0:
                return None
            r, _, _ = select.select([self.fd], [], [], left)
            if r:
                try:
                    self.buf += os.read(self.fd, 256)
                except BlockingIOError:
                    pass

    def ping(self, sid):
        with self.lock:
            p = self.packet(sid, 0x01)
            self._send(p)
            return self._reply(sid, p) is not None

    def read(self, sid, addr, n, tries=2):
        with self.lock:
            for _ in range(tries):
                p = self.packet(sid, 0x02, [addr, n])
                self._send(p)
                r = self._reply(sid, p)
                if r is not None and len(r[1]) == n:
                    return r[1]
            return None

    def write(self, sid, addr, data):
        with self.lock:
            p = self.packet(sid, 0x03, [addr] + list(data))
            self._send(p)
            return self._reply(sid, p) is not None

    def sync_write(self, addr, n, per_id):
        """one packet for many servos; servos do not answer it"""
        params = [addr, n]
        for sid, data in per_id.items():
            params += [sid] + list(data)
        with self.lock:
            p = self.packet(0xFE, 0x83, params)
            os.write(self.fd, p)

    # -- helpers
    def position(self, sid):
        b = self.read(sid, R_POS, 2)
        return None if b is None else (b[0] | (b[1] << 8)) & 0x0FFF

    def info(self, sid):
        b = self.read(sid, R_POS, 2)
        if b is None:
            return None
        v = self.read(sid, R_VOLT, 2) or b'\x00\x00'
        t = self.read(sid, R_TORQUE, 1) or b'\x00'
        return {'pos': (b[0] | (b[1] << 8)) & 0x0FFF, 'volt': v[0] / 10, 'temp': v[1], 'torque': t[0]}

    def torque(self, sid, on):
        return self.write(sid, R_TORQUE, [1 if on else 0])

    def goals(self, ticks, speed=0, acc=0):
        """ticks: {id: position}. speed 0 = as fast as it can; we stream small steps at 50 Hz, so the servo follows the stream"""
        per = {}
        for sid, t in ticks.items():
            t = max(0, min(4095, int(round(t))))
            per[sid] = [acc & 0xFF, t & 0xFF, t >> 8, 0, 0, speed & 0xFF, speed >> 8]
        self.sync_write(R_ACC, 7, per)


# ---------------------------------------------------------------- the Mega: wheels (sketch v6 / v6.1, USB serial 115200)
class Mega:
    """commands (one line each): D vx vy w  (-100..100; vy forward, vx right, w turn right; stops by itself 0.8 s after the last D)
    H 1 / H 0 (block forward for 0.5 s / release), X (stop now), Q (status). Opening the port resets the Mega: wait 2 s."""

    def __init__(self, path):
        self.path, self.fd = path, open_serial(path, 115200)
        self.lock = threading.Lock()
        self.lines, self.status, self.ok = [], '', False
        self.rx = b''
        threading.Thread(target=self._reader, daemon=True).start()
        time.sleep(2.0)                                     # the Mega restarts when the port opens
        for _ in range(10):
            if self.query(1.0):
                self.ok = True
                break

    def _reader(self):
        while True:
            try:
                r, _, _ = select.select([self.fd], [], [], 0.5)
                if not r:
                    continue
                self.rx += os.read(self.fd, 512)
            except (OSError, ValueError):
                time.sleep(0.5)
                continue
            while b'\n' in self.rx:
                line, self.rx = self.rx.split(b'\n', 1)
                s = line.decode('utf-8', 'replace').strip()
                if s:
                    with self.lock:
                        self.lines = (self.lines + [s])[-30:]
                        if s.startswith('Q '):
                            self.status = s; self.ok = True

    def send(self, line):
        with self.lock:
            os.write(self.fd, (line + '\n').encode('ascii'))

    def drive(self, vx, vy, w):
        c = lambda v: max(-100, min(100, int(round(v))))
        self.send('D %d %d %d' % (c(vx), c(vy), c(w)))

    def stop(self):
        self.send('X')

    def hold(self, on):
        self.send('H %d' % (1 if on else 0))

    def query(self, timeout=1.0):
        with self.lock:
            before = self.status
            self.status = ''
        self.send('Q')
        end = time.time() + timeout
        while time.time() < end:
            with self.lock:
                if self.status:
                    return self.status
            time.sleep(0.02)
        with self.lock:
            self.status = before
        return ''


# ---------------------------------------------------------------- IMU (BNO055 on I2C bus 1)
class Imu:
    def __init__(self, addr=None):
        from smbus2 import SMBus
        self.bus = SMBus(1)
        self.addr = None
        for a in ([addr] if addr else [0x29, 0x28]):
            try:
                if self.bus.read_byte_data(a, 0) == 0xA0:
                    self.addr = a
                    break
            except OSError:
                pass
        if self.addr is None:
            raise RuntimeError('no BNO055 on I2C bus 1 (is I2C on? sudo dtparam i2c_arm=on)')
        self.bus.write_byte_data(self.addr, 0x3D, 0x00)
        time.sleep(0.03)
        self.bus.write_byte_data(self.addr, 0x3D, 0x0C)     # NDOF: the chip fuses the three sensors itself
        time.sleep(0.6)

    def read(self):
        d = self.bus.read_i2c_block_data(self.addr, 0x1A, 6)
        s = lambda lo, hi: ((hi << 8 | lo) ^ 0x8000) - 0x8000
        h, r, p = (s(d[k], d[k + 1]) / 16 for k in (0, 2, 4))
        c = self.bus.read_byte_data(self.addr, 0x35)
        return {'heading': h, 'roll': r, 'pitch': p, 'calib': [c >> 6 & 3, c >> 4 & 3, c >> 2 & 3, c & 3]}


# ---------------------------------------------------------------- calibration
def load_calib():
    try:
        with open(CALIB_FILE) as f:
            c = json.load(f)
    except (OSError, ValueError):
        c = {}
    c.setdefault('stand_ticks', {})
    c.setdefault('sign', {})
    return c


def save_calib(c):
    tmp = CALIB_FILE + '.tmp'
    with open(tmp, 'w') as f:
        json.dump(c, f, indent=1)
    os.replace(tmp, CALIB_FILE)


def calib_missing(c):
    """what is still unknown: no stand pose, or joints whose direction was not checked"""
    miss = []
    if len(c['stand_ticks']) < 10:
        miss.append('stand')
    miss += ['sign %d' % i for i in IDS if str(i) not in c['sign']]
    return miss


def clamp_angles(q):
    return [max(math.radians(lo), min(math.radians(hi), a)) for a, (lo, hi) in zip(q, LIMITS)]


def to_ticks(q, c):
    q = clamp_angles(q)
    return {i: c['stand_ticks'][str(i)] + c['sign'][str(i)] * (q[i - 1] - STAND[i - 1]) * TPR for i in IDS}


def to_angles(ticks, c):
    return [STAND[i - 1] + (ticks[i] - c['stand_ticks'][str(i)]) / (c['sign'][str(i)] * TPR) for i in IDS]


def load_motion(name):
    path = os.path.join(MOTION_DIR, os.path.basename(name) + ('' if name.endswith('.json') else '_motion.json'))
    with open(path) as f:
        m = json.load(f)
    return m['joint_pos'], float(m['dt']), m.get('description', '')


def load_drive(name):
    """wheel commands that go with a motion (spin, twirl): per-frame [vx, vy, w] in percent, and the turn (deg) after
    which the wheels stop (read on the IMU). (None, None) for motions without wheels."""
    path = os.path.join(MOTION_DIR, os.path.basename(name) + ('' if name.endswith('.json') else '_motion.json'))
    try:
        with open(path) as f:
            m = json.load(f)
    except (OSError, ValueError):
        return None, None
    return m.get('drive'), m.get('spin_deg')


MOTIONS = ['greeting', 'refuse', 'dance', 'spin', 'twirl', 'nod', 'shake']


# ---------------------------------------------------------------- the body, as brain.py uses it
class Body:
    """armed=False: nothing moves. Wheels need the Mega; servo motions also need body_calib.json complete.
    A motion plays at 50 Hz with its time stretched by 1/speed; stop() freezes the servos where they are (torque stays on) and stops the wheels."""

    def __init__(self, ports=None):
        self.ports = ports or find_ports()
        self.calib = load_calib()
        self.bus = self.mega = self.imu = None
        self.why = {}
        self.armed = False
        self.speed = float(os.environ.get('JUNO_MOTION_SPEED', '1.5'))
        self.playing, self.play_t0, self.play_len = None, 0, 0
        self.abort = threading.Event()
        self.lock = threading.RLock()
        self.drive_cmd, self.drive_until, self.drive_src = (0, 0, 0), 0, ''
        self.last_sent = None
        self.servo_info, self.imu_data = {}, None
        if self.ports.get('servo'):
            try:
                self.bus = Bus(self.ports['servo'])
            except OSError as e:
                self.why['servo'] = str(e)
        else:
            self.why['servo'] = 'red board not found'
        if self.ports.get('mega'):
            try:
                self.mega = Mega(self.ports['mega'])
                if not self.mega.ok:
                    self.why['mega'] = 'Mega did not answer Q (sketch v6?)'
            except OSError as e:
                self.why['mega'] = str(e)
        else:
            self.why['mega'] = 'Mega not found'
        try:
            self.imu = Imu()
        except Exception as e:
            self.why['imu'] = str(e)[:120]
        threading.Thread(target=self._drive_loop, daemon=True).start()
        threading.Thread(target=self._watch_loop, daemon=True).start()

    # -- state for the page
    def status(self):
        with self.lock:
            st = {'armed': self.armed, 'speed': self.speed, 'playing': self.playing,
                  'progress': round(min(1.0, (time.time() - self.play_t0) / self.play_len), 2) if self.playing else None,
                  'servo': bool(self.bus), 'mega': bool(self.mega and self.mega.ok), 'imu': self.imu_data,
                  'calib_missing': calib_missing(self.calib), 'why': dict(self.why),
                  'servos': dict(self.servo_info), 'drive': list(self.drive_cmd) if time.time() < self.drive_until else [0, 0, 0],
                  'mega_status': self.mega.status if self.mega else '', 'stand_saved': self.stand_saved()}
        vs = [s['volt'] for s in st['servos'].values() if s]
        st['servo_volt'] = round(min(vs), 1) if vs else None
        st['servos_online'] = sum(1 for s in st['servos'].values() if s)
        st['servos_holding'] = sum(1 for s in st['servos'].values() if s and s.get('torque'))
        return st

    def can_move_servos(self):
        return self.armed and self.bus is not None and not calib_missing(self.calib)

    # -- safety
    def arm(self, on):
        with self.lock:
            self.armed = bool(on)
        if not on:
            self.stop()

    def stop(self):
        """stop everything now: wheels X, motion aborted, servos hold where they are"""
        self.abort.set()
        with self.lock:
            self.drive_cmd, self.drive_until = (0, 0, 0), 0
        if self.mega:
            try:
                self.mega.stop()
            except OSError:
                pass
        if self.bus:
            try:
                now = {i: self.bus.position(i) for i in IDS}
                self.bus.goals({i: t for i, t in now.items() if t is not None})
            except OSError:
                pass

    # -- wheels: the target lives 0.5 s; the loop repeats it every 0.15 s (the Mega stops by itself 0.8 s after the last D)
    def drive(self, vx, vy, w, src='joystick', ttl=0.5):
        if not self.armed or not self.mega:
            return False
        with self.lock:
            self.drive_cmd, self.drive_until, self.drive_src = (vx, vy, w), time.time() + ttl, src
        return True

    def manual(self):
        """the joystick is in use (its last command is still alive)"""
        with self.lock:
            return self.drive_src == 'joystick' and time.time() < self.drive_until

    def _drive_loop(self):
        was = False
        while True:
            time.sleep(0.15)
            if not self.mega:
                continue
            with self.lock:
                live = self.armed and time.time() < self.drive_until and any(self.drive_cmd)
                cmd = self.drive_cmd
            try:
                if live:
                    self.mega.drive(*cmd)
                    was = True
                elif was:
                    self.mega.stop()
                    was = False
            except OSError as e:
                self.why['mega'] = str(e)

    def hold_forward(self, on):
        if self.mega:
            self.mega.hold(on)

    # -- servos
    def _watch_loop(self):
        """servo positions, voltage, temperature and the IMU, every 2 s (not while a motion plays: the bus is busy)"""
        while True:
            time.sleep(2)
            if self.imu:
                try:
                    self.imu_data = {k: (round(v, 1) if isinstance(v, float) else v) for k, v in self.imu.read().items()}
                except OSError as e:
                    self.why['imu'] = str(e)[:120]
            if self.bus and not self.playing:
                info = {}
                for i in IDS:
                    try:
                        info[i] = self.bus.info(i)
                    except OSError:
                        info[i] = None
                with self.lock:
                    self.servo_info = info

    # -- the legs card on the control page: relax / hold / stand / save
    def stand_saved(self):
        return all(str(i) in self.calib['stand_ticks'] for i in IDS)

    def relax(self):
        """all servos limp (the legs drop: hold the dog or put it on a box)"""
        self.abort.set()
        if not self.bus:
            return False, 'no_servo_board'
        for i in IDS:
            self.bus.torque(i, False)
        self._refresh_info()
        return True, ''

    def hold(self):
        """every servo holds where it is now. Nothing moves"""
        if not self.bus:
            return False, 'no_servo_board'
        if self.playing:
            return False, 'busy'
        missing = [i for i in IDS if self._hold_one(i) is None]
        self._refresh_info()
        return (False, 'no answer from servo ' + ', '.join(map(str, missing))) if missing else (True, '')

    def _hold_one(self, i):
        p = self.bus.position(i)
        if p is not None:
            self.bus.goals({i: p})
            self.bus.torque(i, True)
        return p

    def save_stand(self):
        """the pose the legs are in now becomes the stand pose (the joint directions already found are kept)"""
        if not self.bus:
            return False, 'no_servo_board'
        if self.playing:
            return False, 'busy'
        now = {i: self.bus.position(i) for i in IDS}
        missing = [i for i, p in now.items() if p is None]
        if missing:
            return False, 'no answer from servo ' + ', '.join(map(str, missing))
        edge = [i for i, p in now.items() if p < 300 or p > 3795]
        if edge:
            return False, 'servo %s is near the end of its range: re-centre it first' % ', '.join(map(str, edge))
        if 'home' in self.calib and not calib_missing(self.calib):
            # the calibration anchors stay; this pose becomes the home stand (where Stand goes and the motions start)
            self.calib['home'] = [round(a, 5) for a in to_angles(now, self.calib)]
        else:
            self.calib['stand_ticks'] = {str(i): now[i] for i in IDS}
        save_calib(self.calib)
        return True, ''

    def go_stand(self, boot=False):
        """go to the saved stand pose slowly (<= 0.6 rad/s x speed) and hold it. boot=True: at power-on, before anyone armed the page"""
        if not (self.armed or boot):
            return False, 'not_armed'
        if not self.bus:
            return False, 'no_servo_board'
        if not self.stand_saved():
            return False, 'no_stand_pose'
        if self.playing:
            return False, 'busy'
        home = self.calib.get('home')
        if home and len(home) == 10 and not calib_missing(self.calib):
            target = {i: int(round(t)) for i, t in to_ticks(home, self.calib).items()}   # the home stand
        else:
            target = {i: self.calib['stand_ticks'][str(i)] for i in IDS}
        self.abort.clear()
        with self.lock:
            self.playing, self.play_t0, self.play_len = 'stand', time.time(), 1.0
        threading.Thread(target=self._stand_thread, args=(target, boot), daemon=True).start()
        return True, ''

    def _stand_thread(self, target, boot):
        try:
            start = {}
            for i in IDS:
                p = self.bus.position(i)
                if p is None:
                    raise RuntimeError('servo %d did not answer' % i)
                start[i] = p
            speed = max(0.1, min(2.0, self.speed))
            ramp = max(1.0, max(abs(target[i] - start[i]) for i in IDS) / TPR / 0.6) / speed
            with self.lock:
                self.play_t0, self.play_len = time.time(), ramp
            self.bus.goals(start)
            for i in IDS:
                self.bus.torque(i, True)
            t0 = time.time()
            while True:
                if self.abort.is_set() or not (self.armed or boot):
                    return
                t = time.time() - t0
                a = 1.0 if t >= ramp else 0.5 - 0.5 * math.cos(math.pi * t / ramp)
                self.bus.goals({i: start[i] + (target[i] - start[i]) * a for i in IDS})
                if a >= 1.0:
                    return
                time.sleep(max(0.0, 1.0 / RATE - ((time.time() - t0) - t)))
        except Exception as e:
            self.why['motion'] = 'stand: ' + str(e)[:100]
        finally:
            with self.lock:
                self.playing = None
            self._refresh_info()

    def _refresh_info(self):
        info = {}
        for i in IDS:
            try:
                info[i] = self.bus.info(i)
            except OSError:
                info[i] = None
        with self.lock:
            self.servo_info = info

    def lock_here(self):
        for i in IDS:
            p = self.bus.position(i)
            if p is not None:
                self.bus.goals({i: p})
                self.bus.torque(i, True)

    def free(self):
        for i in IDS:
            self.bus.torque(i, False)

    def _motion_wheels(self, dv, speed=1.0):
        """wheels during a motion: dv = [vx, vy, w] percent (scaled by the motion speed), None = stop"""
        mega = getattr(self, 'mega', None)
        if mega is None:
            return
        if not dv or not any(dv):
            with self.lock:
                self.drive_cmd, self.drive_until = (0, 0, 0), 0.0
            try:
                mega.stop()
            except OSError:
                pass
            return
        c = lambda v: max(-85, min(85, v * speed))       # wheels at most 85% during a motion
        self.drive(c(dv[0]), c(dv[1]), c(dv[2]), src='motion', ttl=0.3)

    def _stream(self, frames, dt, name, drive=None, spin_deg=None):
        """frames: list of 10 angles; plays them at RATE with time stretched by 1/speed.
        drive: optional wheel command per frame; spin_deg: stop turning the wheels after this much turn on the IMU"""
        try:
            return self._stream_inner(frames, dt, name, drive, spin_deg)
        finally:
            if drive:
                self._motion_wheels(None)

    def _stream_inner(self, frames, dt, name, drive, spin_deg):
        c = self.calib
        speed = max(0.05, min(2.0, self.speed))
        start = {}
        for i in IDS:
            p = self.bus.position(i)
            if p is None:
                raise RuntimeError('servo %d did not answer' % i)
            start[i] = p
        first = to_ticks(frames[0], c)
        ramp = max(1.0, max(abs(first[i] - start[i]) for i in IDS) / TPR / 0.6) / speed   # reach the first frame at <= 0.6 rad/s (x speed)
        total = ramp + len(frames) * dt / speed
        spin_n, spin_h, spin_turned, wheels_on = 0, None, 0.0, False
        with self.lock:
            self.playing, self.play_t0, self.play_len = name, time.time(), total
        for i in IDS:
            self.bus.torque(i, True)
        t0 = time.time()
        try:
            while True:
                if self.abort.is_set() or not self.armed:
                    return False
                t = time.time() - t0
                if t < ramp:
                    a = 0.5 - 0.5 * math.cos(math.pi * t / ramp)
                    goal = {i: start[i] + (first[i] - start[i]) * a for i in IDS}
                else:
                    f = (t - ramp) * speed / dt
                    k = int(f)
                    if k >= len(frames) - 1:
                        self.bus.goals(to_ticks(frames[-1], c))
                        return True
                    u = f - k
                    q = [frames[k][j] * (1 - u) + frames[k + 1][j] * u for j in range(10)]
                    goal = to_ticks(q, c)
                    if drive:
                        dv = list(drive[min(k, len(drive) - 1)])
                        if spin_deg and dv[2]:
                            spin_n += 1
                            imu = getattr(self, 'imu', None)
                            if spin_n % 5 == 0 and imu is not None:
                                try:
                                    hd = imu.read()['heading']
                                except Exception:
                                    hd = None
                                if hd is not None:
                                    if spin_h is not None:
                                        spin_turned += abs((hd - spin_h + 180) % 360 - 180)
                                    spin_h = hd
                            if spin_turned >= spin_deg:
                                dv[2] = 0
                        if any(dv):
                            self._motion_wheels(dv, speed)
                            wheels_on = True
                        elif wheels_on:
                            self._motion_wheels(None)
                            wheels_on = False
                self.bus.goals(goal)
                time.sleep(max(0.0, 1.0 / RATE - ((time.time() - t0) - t)))
        finally:
            with self.lock:
                self.playing = None

    def play(self, name):
        """run a motion in the background. Returns (started, reason)"""
        if not self.armed:
            return False, 'not_armed'
        if not self.bus:
            return False, 'no_servo_board'
        if self.playing:
            return False, 'busy'
        if name == 'stand':                      # the saved stand pose needs no joint directions: go there tick by tick
            return self.go_stand()
        if calib_missing(self.calib):
            return False, 'not_calibrated'
        else:
            try:
                frames, dt, _ = load_motion(name)
            except (OSError, ValueError, KeyError):
                return False, 'unknown_motion'
        self.abort.clear()
        with self.lock:
            self.playing, self.play_t0, self.play_len = name, time.time(), 1.0
        drive, spin_deg = load_drive(name)
        threading.Thread(target=self._play_thread, args=(frames, dt, name, drive, spin_deg), daemon=True).start()
        return True, ''

    def _play_thread(self, frames, dt, name, drive=None, spin_deg=None):
        try:
            self._stream(frames, dt, name, drive, spin_deg)
        except Exception as e:
            self.why['motion'] = '%s: %s' % (name, str(e)[:100])
            with self.lock:
                self.playing = None


# ---------------------------------------------------------------- command line (for calibration, from the remote shell)
def need(obj, what):
    if not obj:
        sys.exit('%s not found. Plugged in? python3 body.py ports' % what)


def cli(argv):
    cmd = argv[1] if len(argv) > 1 else 'help'
    if cmd in ('help', '-h', '--help'):
        print(__doc__)
        return
    if cmd == 'ports':
        for k, v in find_ports().items():
            print('%-6s %s' % (k, v))
        return
    if cmd == 'imu':
        imu = Imu()
        end = time.time() + float(argv[2] if len(argv) > 2 else 5)
        while time.time() < end:
            d = imu.read()
            print('heading %6.1f  roll %6.1f  pitch %6.1f  calib %s' % (d['heading'], d['roll'], d['pitch'], d['calib']), flush=True)
            time.sleep(0.5)
        return
    p = find_ports()
    c = load_calib()
    if cmd == 'wheels':
        need(p.get('mega'), 'Mega')
        m = Mega(p['mega'])
        if not m.ok:
            sys.exit('the Mega did not answer (is sketch v6 / v6.1 uploaded?)')
        vx, vy, w = (float(x) for x in argv[2:5])
        end = time.time() + float(argv[5] if len(argv) > 5 else 1)
        while time.time() < end:
            m.drive(vx, vy, w)
            time.sleep(0.15)
        m.stop()
        print('done')
        return
    need(p.get('servo'), 'red board')
    bus = Bus(p['servo'])
    if cmd == 'read':
        for i in IDS:
            inf = bus.info(i)
            name = '%2d %-6s %s' % (i, NAMES[i - 1], LABELS[i - 1])
            if inf is None:
                print(name, ' -- no answer')
                continue
            ang = ''
            if not calib_missing(c):
                ang = '  angle %6.1f deg' % math.degrees(to_angles({j: (inf['pos'] if j == i else c['stand_ticks'][str(j)]) for j in IDS}, c)[i - 1])
            print('%s  pos %4d  %4.1f V  %2d C  torque %s%s' % (name, inf['pos'], inf['volt'], inf['temp'], 'on' if inf['torque'] else 'off', ang))
        miss = calib_missing(c)
        print('calibration:', 'complete' if not miss else 'missing ' + ', '.join(miss))
    elif cmd == 'free':
        for i in IDS:
            bus.torque(i, False)
        print('all servos limp. Pose the legs by hand, then: python3 body.py save-stand')
    elif cmd == 'lock':
        for i in IDS:
            pos = bus.position(i)
            if pos is not None:
                bus.goals({i: pos})
                bus.torque(i, True)
        print('all servos hold their place')
    elif cmd == 'save-stand':
        ticks = {}
        for i in IDS:
            pos = bus.position(i)
            if pos is None:
                sys.exit('servo %d did not answer: nothing saved' % i)
            ticks[str(i)] = pos
        c['stand_ticks'] = ticks
        c['saved'] = time.strftime('%Y-%m-%d %H:%M')
        save_calib(c)
        for i in IDS:
            bus.goals({i: ticks[str(i)]})
            bus.torque(i, True)
        print('stand pose saved and held:', ' '.join('%s:%s' % kv for kv in ticks.items()))
    elif cmd == 'nudge':
        i = int(argv[2])
        deg = float(argv[3]) if len(argv) > 3 else 8.0
        deg = max(-15.0, min(15.0, deg))
        pos = bus.position(i)
        if pos is None:
            sys.exit('servo %d did not answer' % i)
        d = deg * TPR * math.pi / 180
        bus.torque(i, True)
        for k in range(26):                            # out in 0.5 s, back in 0.5 s
            a = math.sin(math.pi * k / 25)
            bus.goals({i: pos + d * a})
            time.sleep(0.04)
        bus.goals({i: pos})
        exp = {'hip': 'thigh swings toward the tail', 'knee': 'shin swings toward the tail', 'neck': "head turns to the dog's left", 'nod': 'nose goes down'}[NAMES[i - 1].split('_')[-1]]
        print('servo %d (%s) moved its ticks UP by %.0f deg and back.' % (i, LABELS[i - 1], deg))
        print('If it went the way of "%s": python3 body.py sign %d +1   otherwise: python3 body.py sign %d -1' % (exp, i, i))
    elif cmd == 'sign':
        i, s = int(argv[2]), int(argv[3])
        if s not in (1, -1):
            sys.exit('sign is +1 or -1')
        c['sign'][str(i)] = s
        save_calib(c)
        miss = calib_missing(c)
        print('servo %d sign %+d saved. Still missing: %s' % (i, s, ', '.join(miss) or 'nothing'))
    elif cmd in ('stand', 'play'):
        miss = calib_missing(c)
        if miss:
            sys.exit('calibration not complete: ' + ', '.join(miss))
        b = Body.__new__(Body)
        b.bus, b.calib, b.armed, b.lock, b.abort, b.why = bus, c, True, threading.RLock(), threading.Event(), {}
        b.playing = None
        if cmd == 'stand':
            b.speed = float(argv[2]) if len(argv) > 2 else 0.3
            frames, dt, name = [STAND, STAND], 0.5, 'stand'
        else:
            name = argv[2]
            b.speed = float(argv[3]) if len(argv) > 3 else 0.3
            frames, dt, desc = load_motion(name)
            print(desc)
        print('playing %s at speed %.2f. Ctrl+C freezes it.' % (name, b.speed), flush=True)
        try:
            ok = b._stream(frames, dt, name)
            print('done' if ok else 'stopped')
        except KeyboardInterrupt:
            for i in IDS:
                pos = bus.position(i)
                if pos is not None:
                    bus.goals({i: pos})
            print('frozen')
    else:
        sys.exit('unknown command %r. python3 body.py help' % cmd)


if __name__ == '__main__':
    cli(sys.argv)
