import os, subprocess, sys, tempfile, time, json
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
from fakes import FakeServos, FakeMega
sv, mg = FakeServos(), FakeMega()
tmp = tempfile.mkdtemp(); env = dict(os.environ, JUNO_SERVO_PORT=sv.path, JUNO_MEGA_PORT=mg.path, JUNO_CALIB=os.path.join(tmp, 'c.json'))
B = os.path.join(HERE, '..', 'body.py')
def run(*a): r = subprocess.run([sys.executable, B, *a], env=env, capture_output=True, text=True, timeout=60); return r.returncode, r.stdout + r.stderr
ok = fail = 0
def check(n, c, x=''):
    global ok, fail
    print(('PASS ' if c else 'FAIL ') + n, '' if c else x); ok += c; fail += (not c)
for i in range(1, 11): sv.pos[i] = 1000 + i
rc, out = run('read'); check('read lists 10 servos, calib missing', out.count(' pos ') == 10 and 'missing stand' in out, out)
rc, out = run('free'); check('free -> torque off', all(v == 0 for v in sv.torque.values()), out)
rc, out = run('save-stand'); c = json.load(open(env['JUNO_CALIB'])); check('save-stand stores ticks and locks', c['stand_ticks']['5'] == 1005 and all(sv.torque.values()), out)
sv.goals_log.clear(); rc, out = run('nudge', '3', '8')
peak = max(g.get(3, 1003) for _, g in sv.goals_log) if sv.goals_log else None
check('nudge moves ~8 deg out and back', peak and 85 <= peak - 1003 <= 95 and sv.pos[3] == 1003, (peak, sv.pos[3], out))
check('nudge prints the expected direction', 'thigh swings toward the tail' in out, out)
rc, out = run('stand'); check('stand refused until signs are set', rc != 0 and 'sign 1' in out, out)
for i in range(1, 11): run('sign', str(i), '+1' if i % 2 else '-1')
c = json.load(open(env['JUNO_CALIB'])); check('signs saved', len(c['sign']) == 10 and c['sign']['2'] == -1)
rc, out = run('read'); check('read shows angles once calibrated', 'angle' in out and 'complete' in out, out)
for i in range(1, 11): sv.pos[i] = 1000 + i + 50
rc, out = run('stand', '1.0'); check('stand runs back to the saved pose', rc == 0 and all(abs(sv.pos[i] - (1000 + i)) <= 1 for i in range(1, 11)), (out, sv.pos))
n0 = len(mg.lines); rc, out = run('wheels', '0', '40', '0', '0.5')
ds = [s for _, s in mg.lines[n0:]]
check('wheels sends D then X', rc == 0 and 'D 0 40 0' in ds and ds[-1] == 'X', (ds, out))
print('\n%d passed, %d failed' % (ok, fail)); sys.exit(1 if fail else 0)
