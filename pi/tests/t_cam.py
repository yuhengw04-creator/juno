"""Look and describe, on the Pi program with the fixed-line model.
8077: no camera (test picture only) · 8076: a stand-in camera (JUNO_CAMERA_CMD="cat shots/test_door.jpg") · 8075: a camera that fails (JUNO_CAMERA_CMD=false)"""
import base64, io, json, os, sys, time, urllib.error, urllib.request
from PIL import Image, ImageDraw
H = os.path.dirname(os.path.abspath(__file__))
fails = []
def check(c, msg, extra=''):
    print(('ok   ' if c else 'FAIL ') + msg + (('   -> ' + str(extra)) if (extra != '' and not c) else ''))
    if not c: fails.append(msg)
def mk(B):
    def get(p, raw=False):
        r = urllib.request.urlopen(B + p, timeout=8); b = r.read(); return (b, r.headers.get('Content-Type')) if raw else json.loads(b)
    def post(p, d=None, body=None):
        r = urllib.request.Request(B + p, data=body if body is not None else json.dumps(d or {}).encode(), headers={'Content-Type': 'application/json'})
        try: return 200, json.load(urllib.request.urlopen(r, timeout=8))
        except urllib.error.HTTPError as e: return e.code, json.load(e)
    def fresh():                                   # new session; returns the id after which this test's events start
        post('/api/reset'); get('/api/state?since=0'); time.sleep(0.5); return get('/api/state?since=0')['last']
    def events(base): return get(f'/api/state?since={base}')['events']
    def juno(base, kind=None): return [e for e in events(base) if e['who'] == 'juno' and (kind is None or e.get('kind') == kind)]
    def wait(cond, t=6, label=''):
        t0 = time.time()
        while time.time() - t0 < t:
            if cond(): return True
            time.sleep(0.1)
        check(False, 'timeout: ' + label); return False
    return get, post, fresh, events, juno, wait

def door(path):                                    # a small drawing of a door with a number plate, for looking at
    im = Image.new('RGB', (800, 600), (214, 208, 196)); d = ImageDraw.Draw(im)
    d.rectangle([0, 470, 800, 600], fill=(120, 112, 100)); d.rectangle([470, 90, 700, 470], fill=(122, 84, 52), outline=(60, 40, 24), width=6)
    d.ellipse([650, 270, 676, 296], fill=(210, 190, 90)); d.rectangle([370, 180, 450, 230], fill=(250, 250, 250), outline=(30, 30, 30), width=3)
    d.text((388, 192), '204', fill=(10, 10, 10), font_size=30); im.save(path, 'JPEG', quality=85)
PIC = os.path.join(H, 'shots', 'test_door.jpg')
if __name__ == '__main__' and len(sys.argv) > 1 and sys.argv[1] == 'make':
    os.makedirs(os.path.dirname(PIC), exist_ok=True); door(PIC); print(PIC, os.path.getsize(PIC)); sys.exit(0)
pic = open(PIC, 'rb').read(); b64 = base64.b64encode(pic).decode()

# ---------------- no camera: the test picture stands in ----------------
get, post, fresh, events, juno, wait = mk('http://127.0.0.1:8077'); base = fresh()
st = lambda: get('/api/state?since=999999')['state']
check(st()['camera'] == 'none', 'no camera on this machine: the state says none', st()['camera'])
post('/api/look', {'lang': 'en'}); wait(lambda: juno(base, 'look_failed'), label='look with no camera')
j = juno(base, 'look_failed')[-1]; check(j['text'] == "I can't look. No camera is connected." and j['action'] == 'none', 'Look with no camera: says so', j['text'])
u = [e for e in events(base) if e['who'] == 'user']; check(u and u[-1]['text'] == 'look' and u[-1]['via'] == 'chip', 'the press shows up in the conversation', u[-1:])
post('/api/say', {'text': 'take a look'}); wait(lambda: len(juno(base, 'user_said')) >= 1, label='asked in words, no camera')
check(juno(base, 'user_said')[-1]['text'] == "I don't have a camera connected. The next four meters are clear." and not [e for e in events(base) if e.get('kind') == 'frame'], 'asked in words with no camera: no picture, an honest answer', juno(base, 'user_said')[-1]['text'])
code, r = post('/api/camera', {'jpeg_b64': 'aGVsbG8gd29ybGQ='}); check(code == 400, 'something that is not a picture is refused', (code, r))
code, r = post('/api/camera', {'jpeg_b64': '***'}); check(code == 400, 'broken data is refused', (code, r))
code, r = post('/api/camera', body=b'{"jpeg_b64":"' + b'A'*8_100_000 + b'"}'); check(code == 413, 'a file that is far too large is refused', code)
code, r = post('/api/camera', {'jpeg_b64': b64}); check(code == 200 and r['camera'] == 'test picture' and st()['camera'] == 'test picture', 'a test picture stands in for the camera', r)
post('/api/look', {'lang': 'en'}); wait(lambda: juno(base, 'camera_frame'), label='look at the test picture')
j = juno(base, 'camera_frame')[-1]; fr = [e for e in events(base) if e.get('kind') == 'frame']
check(j['text'] == f'I can see a picture of {len(pic)} bytes.' and j['action'] == 'none', 'the model receives the picture itself', j['text'])
check(len(fr) == 1 and 'test picture' in fr[0]['text'], 'the page is told a picture was taken', fr)
b, ct = get(f"/api/frame?id={fr[0]['frame']}", raw=True); check(b == pic and ct == 'image/jpeg', 'the page can show that picture')
try: get('/api/frame?id=999'); check(False, 'unknown picture id')
except urllib.error.HTTPError as e: check(e.code == 404, 'an unknown picture id gives 404')
n0 = len(juno(base)); post('/api/say', {'text': 'take a look'}); wait(lambda: len(juno(base)) >= n0 + 2, label='asked in words')
a, b2 = juno(base)[-2:]; check(a['text'] == 'Let me look.' and a['action'] == 'look' and a['executed'] and b2['kind'] == 'camera_frame' and b2['text'].startswith('I can see a picture'), 'asked in words: "Let me look.", then the description', (a['text'], b2['text']))
n0 = len(juno(base)); post('/api/look', {'lang': 'zh'}); wait(lambda: len(juno(base)) >= n0 + 1, label='look, Chinese page')
check(juno(base)[-1]['text'] == f'我看到一张 {len(pic)} 字节的照片。' and juno(base)[-1]['lang'] == 'zh', 'the answer follows the language of the page', juno(base)[-1]['text'])
log = urllib.request.urlopen('http://127.0.0.1:8077/api/log').read().decode()
check(b64[:60] not in log and 'picture taken' in log, 'the log records that a picture was taken, not the picture')
post('/api/say', {'text': 'go'}); wait(lambda: st()['mode'] == 'walking', label='walking'); post('/api/look', {'lang': 'en'}); time.sleep(0.6); check(st()['mode'] == 'walking', 'looking does not stop or start the walk')
code, r = post('/api/camera', {'clear': True}); check(r['camera'] == 'none' and st()['camera'] == 'none', 'the test picture can be removed', r)
post('/api/camera', {'jpeg_b64': b64}); post('/api/reset'); time.sleep(0.3); check(st()['camera'] == 'none', 'a new session starts without a picture')

# ---------------- a stand-in camera ----------------
get, post, fresh, events, juno, wait = mk('http://127.0.0.1:8076'); base = fresh()
wait(lambda: st()['camera'] == 'ready', t=4, label='camera found'); check(st()['camera'] == 'ready', 'with a camera the state says ready', st()['camera'])
post('/api/look', {'lang': 'en'}); wait(lambda: juno(base, 'camera_frame'), label='look through the camera')
j = juno(base, 'camera_frame')[-1]; fr = [e for e in events(base) if e.get('kind') == 'frame']
check(j['text'] == f'I can see a picture of {len(pic)} bytes.' and fr and 'cat' in fr[0]['text'], 'a fresh picture from the camera reaches the model', (j['text'], fr))
post('/api/camera', {'jpeg_b64': base64.b64encode(pic + b'\x00'*10).decode()}); check(st()['camera'] == 'test picture', 'a test picture wins over the camera while it is set')
n0 = len(juno(base)); post('/api/look', {'lang': 'en'}); wait(lambda: len(juno(base)) > n0, label='look at the test picture again'); check(juno(base)[-1]['text'] == f'I can see a picture of {len(pic) + 10} bytes.', 'and it is the one described', juno(base)[-1]['text'])

# ---------------- a camera that gives nothing ----------------
get, post, fresh, events, juno, wait = mk('http://127.0.0.1:8075'); base = fresh()
post('/api/look', {'lang': 'en'}); wait(lambda: juno(base, 'look_failed'), label='camera fails')
check(juno(base, 'look_failed')[-1]['text'] == "I couldn't take a picture." and not [e for e in events(base) if e.get('kind') == 'frame'], 'a camera that gives no picture: Juno says so', juno(base)[-1:])
print('\n' + ('ALL OK' if not fails else f'{len(fails)} FAILED: ' + '; '.join(fails))); sys.exit(1 if fails else 0)
