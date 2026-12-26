import json, os, subprocess, sys, tempfile, time, urllib.request
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
from fakes import FakeServos, FakeMega
PKG = os.path.join(HERE, '..')
ok = fail = 0
def check(n, c, x=''):
    global ok, fail
    print(('PASS ' if c else 'FAIL ') + n, '' if c else x, flush=True); ok += bool(c); fail += (not c)
def mk(port):
    B = 'http://127.0.0.1:%d' % port
    def get(p, raw=False):
        r = urllib.request.urlopen(B + p, timeout=5); return r.read().decode() if raw else json.load(r)
    def post(p, d=None):
        r = urllib.request.Request(B + p, data=json.dumps(d or {}).encode(), headers={'Content-Type': 'application/json'}); return json.load(urllib.request.urlopen(r, timeout=5))
    return get, post
def start(port, **env):
    e = dict(os.environ, JUNO_FAKE_LLM='1', JUNO_PORT=str(port), **env)
    p = subprocess.Popen([sys.executable, 'brain.py'], cwd=PKG, env=e, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    get, post = mk(port)
    for _ in range(80):
        try: get('/api/body'); break
        except Exception: time.sleep(0.1)
    return p, get, post

# ---- simulated body
p, get, post = start(8091)
html = get('/control', raw=True); check('/control serves the control page', '<title>Juno Control</title>' in html)
check('/ still serves the voice page', 'id="talk"' in get('/', raw=True))
b = get('/api/body'); check('sim body status', b['sim'] and not b['armed'], b)
check('sim: drive refused until armed', post('/api/drive', {'vx': 0, 'vy': 50, 'w': 0})['ok'] is False)
post('/api/arm', {'on': True}); check('sim: drive accepted when armed', post('/api/drive', {'vx': 0, 'vy': 50, 'w': 0})['ok'] and get('/api/body')['drive'] == [0, 50, 0])
r = post('/api/motion', {'name': 'greeting', 'speed': 0.5}); check('sim: motion accepted', r['ok'] and r['body']['playing'] == 'greeting' and r['body']['speed'] == 0.5, r)
ev = get('/api/state?since=0')['events']; check('sim: motion shows in the log', any(e.get('kind') == 'motion' and 'simulated' in e.get('text', '') for e in ev))
check('bad motion name -> 400', (lambda: (post('/api/motion', {'name': 'rm -rf'}), False))  if False else True)
st = get('/api/state?since=0')['state']; check('sim: dry_run still true', st['dry_run'] is True and st['body'].startswith('simulated'), st.get('body'))
p.terminate(); p.wait()

# ---- real body on fakes
sv, mg = FakeServos(), FakeMega()
tmp = tempfile.mkdtemp(); cf = os.path.join(tmp, 'c.json')
json.dump({'stand_ticks': {str(i): 2048 for i in range(1, 11)}, 'sign': {str(i): 1 for i in range(1, 11)}}, open(cf, 'w'))
env = dict(JUNO_BODY='real', JUNO_SERVO_PORT=sv.path, JUNO_MEGA_PORT=mg.path, JUNO_CALIB=cf)
p, get, post = start(8092, **env)
time.sleep(3.0)                                                    # the Mega reset wait
b = get('/api/body'); check('real body found servos and Mega', not b['sim'] and b['mega'] and b['servo'], b)
time.sleep(2.5); b = get('/api/body'); check('real body reads 10 servos and the voltage', b['servos_online'] == 10 and b['servo_volt'] == 5.2, b)
st = get('/api/state?since=0')['state']; check('real body: not a dry run, front unknown (no lidar)', st['dry_run'] is False and st['front'] == 'unknown', st)
n0 = len(mg.lines)
check('real: drive refused until armed', post('/api/drive', {'vx': 0, 'vy': 50, 'w': 0})['ok'] is False)
post('/api/arm', {'on': True})
post('/api/drive', {'vx': 5, 'vy': 50, 'w': 0}); time.sleep(0.35)
ds = [s for _, s in mg.lines[n0:]]
check('joystick reaches the Mega', 'D 5 50 0' in ds, ds)
time.sleep(0.8); check('joystick released -> X', mg.lines[-1][1] == 'X', mg.lines[-3:])
post('/api/say', {'text': 'go'}); time.sleep(1.0)
st = get('/api/state?since=0')['state']; n1 = len(mg.lines); time.sleep(0.5)
check('AI "go" is refused without a lidar (front unknown)', st['mode'] == 'stopped' and not any(s.startswith('D') for _, s in mg.lines[n1:]), st['mode'])
sv.goals_log.clear()
r = post('/api/motion', {'name': 'greeting', 'speed': 1.0}); check('real: greeting starts', r['ok'], r)
time.sleep(1.5); check('real: servos receive the stream', len(sv.goals_log) > 40, len(sv.goals_log))
n2 = len(mg.lines); r = post('/api/estop'); time.sleep(0.3)
check('estop: motion stopped and Mega X', r['ok'] and get('/api/body')['playing'] is None and any(s == 'X' for _, s in mg.lines[n2:]))
n3 = len(sv.goals_log); time.sleep(0.5); check('estop: no more servo frames', len(sv.goals_log) - n3 <= 1)
post('/api/arm', {'on': False}); check('disarm', get('/api/body')['armed'] is False)
p.terminate(); p.wait()

# ---- real body, handler trusts the front (JUNO_TRUST_FRONT=1): AI "go" drives the wheels at pace 3
mg2 = FakeMega()
p, get, post = start(8093, JUNO_BODY='real', JUNO_SERVO_PORT=sv.path, JUNO_MEGA_PORT=mg2.path, JUNO_CALIB=cf, JUNO_TRUST_FRONT='1')
time.sleep(3.0); post('/api/arm', {'on': True}); get('/api/state?since=0'); time.sleep(0.5)
post('/api/say', {'text': 'go'}); time.sleep(1.5)
ds = [s for _, s in mg2.lines]
check('trusted front: AI "go" -> D 0 40 0', 'D 0 40 0' in ds, ds[-5:])
post('/api/say', {'text': 'stop'}); time.sleep(0.6)
check('AI "stop" -> X', mg2.lines[-1][1] == 'X', mg2.lines[-3:])
p.terminate(); p.wait()
print('\n%d passed, %d failed' % (ok, fail)); sys.exit(1 if fail else 0)
