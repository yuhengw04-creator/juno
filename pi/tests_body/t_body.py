import json, math, os, sys, tempfile, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, '..'))
tmp = tempfile.mkdtemp()
os.environ['JUNO_CALIB'] = os.path.join(tmp, 'calib.json')
from fakes import FakeServos, FakeMega
import body

ok = fail = 0
def check(name, cond, extra=''):
    global ok, fail
    if cond:
        ok += 1; print('PASS', name)
    else:
        fail += 1; print('FAIL', name, extra)

for echo in (False, True):
    sv = FakeServos(echo=echo)
    bus = body.Bus(sv.path)
    check(f'ping (echo={echo})', bus.ping(1) and not bus.ping(42))
    sv.pos[3] = 1234
    check(f'read position (echo={echo})', bus.position(3) == 1234)
    inf = bus.info(5)
    check(f'info volt/temp (echo={echo})', inf and inf['volt'] == 5.2 and inf['temp'] == 31, inf)
    check(f'torque write (echo={echo})', bus.torque(4, True) and sv.torque[4] == 1)
    bus.goals({1: 100, 2: 4000, 7: -50, 8: 9999})
    time.sleep(0.05)
    check(f'sync write + clamp (echo={echo})', sv.pos[1] == 100 and sv.pos[2] == 4000 and sv.pos[7] == 0 and sv.pos[8] == 4095, sv.pos)
    bus.close()

# --- calibration + mapping
c = {'stand_ticks': {str(i): 2048 + 10 * i for i in body.IDS}, 'sign': {str(i): (1 if i % 2 else -1) for i in body.IDS}}
check('calib_missing complete', body.calib_missing(c) == [])
check('calib_missing partial', body.calib_missing({'stand_ticks': {}, 'sign': {'1': 1}})[:2] == ['stand', 'sign 2'])
t = body.to_ticks(body.STAND, c)
check('stand angles -> stand ticks', all(abs(t[i] - c['stand_ticks'][str(i)]) < 1e-6 for i in body.IDS))
q = list(body.STAND); q[0] += 0.1; q[1] += 0.1
t = body.to_ticks(q, c)
check('sign applied', abs(t[1] - (2058 + 0.1 * body.TPR)) < 1e-6 and abs(t[2] - (2068 - 0.1 * body.TPR)) < 1e-6)
q = list(body.STAND); q[0] = math.radians(200)
check('joint limits clamp', abs(body.to_ticks(q, c)[1] - (2058 + (math.radians(60) - body.STAND[0]) * body.TPR)) < 1e-6)
back = body.to_angles(body.to_ticks(body.STAND, c), c)
check('ticks -> angles round trip', all(abs(a - b) < 1e-9 for a, b in zip(back, body.STAND)))
for n in body.MOTIONS:
    fr, dt, d = body.load_motion(n)
    check(f'motion {n} loads', len(fr) >= 50 and len(fr[0]) == 10 and dt == 0.02)
    lim = all(math.radians(lo) - 1e-6 <= f[j] <= math.radians(hi) + 1e-6 for f in fr for j, (lo, hi) in enumerate(body.LIMITS))
    check(f'motion {n} inside the joint limits', lim)

# --- Body with fakes
body.save_calib(c)
sv, mg = FakeServos(), FakeMega()
for i in body.IDS:
    sv.pos[i] = c['stand_ticks'][str(i)] + 300           # legs somewhere else
b = body.Body(ports={'servo': sv.path, 'mega': mg.path})
check('Mega answered Q', b.mega and b.mega.ok, b.why)
check('not armed: drive refused', b.drive(0, 50, 0) is False)
check('not armed: play refused', b.play('greeting') == (False, 'not_armed'))
b.arm(True)
n0 = len(mg.lines)
check('armed: drive accepted', b.drive(10, 50, -20))
time.sleep(0.4)
ds = [s for _, s in mg.lines[n0:] if s.startswith('D')]
check('drive repeats D to the Mega', len(ds) >= 2 and ds[0] == 'D 10 50 -20', ds)
check('joystick counts as manual', b.manual())
time.sleep(0.7)
tail = [s for _, s in mg.lines[-3:]]
check('drive expires -> X', 'X' in tail and not b.manual(), tail)

b.speed = 1.0
t0 = time.time()
check('play stand starts', b.play('stand') == (True, ''))
check('second play refused while busy', b.play('greeting') == (False, 'busy'))
while b.playing and time.time() - t0 < 10:
    time.sleep(0.05)
st = {i: sv.pos[i] for i in body.IDS}
check('stand reached', all(abs(st[i] - c['stand_ticks'][str(i)]) <= 1 for i in body.IDS), st)
# max step per frame during the ramp
steps = []
prev = None
for _, g in sv.goals_log:
    if prev and len(g) == 10:
        steps.append(max(abs(g[i] - prev[i]) for i in g))
    if len(g) == 10:
        prev = g
check('ramp is smooth (no jump > 40 ticks per frame at speed 1)', steps and max(steps) <= 40, max(steps) if steps else None)

# greeting at speed 1: duration ~ ramp + 8 s; check it plays and that STOP aborts
sv.goals_log.clear()
check('play greeting starts', b.play('greeting') == (True, ''))
time.sleep(3.0)
mid = len(sv.goals_log)
check('greeting streams ~50 Hz', 120 <= mid <= 160, mid)
fr, dt, _ = body.load_motion('greeting')
b.stop()
time.sleep(0.3)
check('stop aborts the motion', b.playing is None)
n1 = len(sv.goals_log)
time.sleep(0.5)
check('nothing streamed after stop', len(sv.goals_log) - n1 <= 1, len(sv.goals_log) - n1)
# compare a frame to the reference: at t=3 s (ramp ~1 s), frame ~ (3-ramp)/0.02
st = b.status()
check('status fields', st['armed'] and st['servos_online'] == 10 and st['servo_volt'] == 5.2 and st['calib_missing'] == [], st)
b.arm(False)
check('disarm', not b.status()['armed'])

# speed scaling: at 0.3 a stand ramp takes >= 1/0.3 s
b.arm(True); b.speed = 0.3
for i in body.IDS:
    sv.pos[i] = c['stand_ticks'][str(i)] + 100
t0 = time.time(); b.play('stand')
while b.playing and time.time() - t0 < 20:
    time.sleep(0.05)
dur = time.time() - t0
check('speed 0.3 stretches time', dur >= 3.2, round(dur, 2))

# uncalibrated body refuses motions but drives
body.save_calib({'stand_ticks': {}, 'sign': {}})
b2 = body.Body(ports={'servo': sv.path, 'mega': mg.path})
b2.arm(True)
check('uncalibrated: play refused', b2.play('greeting') == (False, 'not_calibrated'))
check('uncalibrated: wheels still drive', b2.drive(0, 30, 0))
b2.arm(False)
print('\n%d passed, %d failed' % (ok, fail))
sys.exit(1 if fail else 0)
