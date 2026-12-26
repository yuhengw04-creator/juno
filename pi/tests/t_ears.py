"""The Pi's own ears and voice (v0.6), with the stand-in engine: a tone stands for a phrase (ears.FakeEngine.WORDS says which).
8074: JUNO_FAKE_LLM=1 JUNO_EARS=fake JUNO_DEBUG=1 python3 brain.py      8077: the plain test dog (no ears: sherpa-onnx is not installed here)"""
import io, json, sys, time, urllib.error, urllib.request, wave
import numpy as np
RATE = 16000
fails = []
def check(c, msg, extra=''):
    print(('ok   ' if c else 'FAIL ') + msg + (('   -> ' + str(extra)) if (extra != '' and not c) else ''))
    if not c: fails.append(msg)
def mk(B):
    def get(p, raw=False):
        r = urllib.request.urlopen(B + p, timeout=8); b = r.read(); return (b, r.headers.get('Content-Type')) if raw else json.loads(b)
    def post(p, d=None, body=None, raw=False):
        r = urllib.request.Request(B + p, data=body if body is not None else json.dumps(d or {}).encode(), headers={'Content-Type': 'application/octet-stream' if body is not None else 'application/json'})
        try:
            with urllib.request.urlopen(r, timeout=8) as f: b = f.read(); return 200, (b if raw else json.loads(b))
        except urllib.error.HTTPError as e: return e.code, json.load(e)
    return get, post
def wait(cond, t=5, label=''):
    t0 = time.time()
    while time.time() - t0 < t:
        if cond(): return True
        time.sleep(0.05)
    check(False, 'timeout: ' + label); return False
def tone(hz, secs=0.6, amp=0.3):
    t = np.arange(int(RATE*secs))/RATE; x = amp*np.sin(2*np.pi*hz*t); k = 160; x[:k] *= np.linspace(0, 1, k); x[-k:] *= np.linspace(1, 0, k); return (x*32767).astype('<i2')
def hush(secs): return np.zeros(int(RATE*secs), '<i2')

get, post = mk('http://127.0.0.1:8074')
RUN = '%06x' % int(time.time()*1000 % 0xffffff)              # every page that opens its microphone has a name of its own
class Mic:
    """a phone page's microphone: sends sound in pieces of a tenth of a second"""
    def __init__(self, sid): self.sid, self.seq, self.ear = sid[:4] + RUN, 0, None
    def send(self, pcm, playing=False, rt=0.0):
        for i in range(0, len(pcm), 1600):
            self.seq += 1; code, r = post(f'/api/audio?sid={self.sid}&seq={self.seq}&p={int(bool(playing))}', body=pcm[i:i + 1600].tobytes()); self.ear = r['ear']
            if rt: time.sleep(0.1*rt)
        return self.ear
    def hn(self): return (self.ear.get('heard') or {}).get('n', 0) if self.ear else 0
    def say(self, hz, secs=0.6, playing=False, rt=0.0, gap=0.7):          # a phrase, the pause after it, and its words back from the recognizer
        n0 = self.hn(); self.send(tone(hz, secs), playing, rt); self.send(hush(gap), False, rt)
        wait(lambda: self.send(hush(0.1)) and self.hn() > n0, t=4, label=f'phrase {hz} heard'); return self.ear
def fresh():
    post('/api/reset'); get('/api/state?since=0'); time.sleep(0.5); return get('/api/state?since=0')['last']
def events(base): return get(f'/api/state?since={base}')['events']
def users(base): return [(e['text'], e.get('via'), e.get('lang')) for e in events(base) if e['who'] == 'user']
def juno(base): return [e for e in events(base) if e['who'] == 'juno']
st = lambda: get('/api/state?since=999999')['state']

# ---------------- what the page is told ----------------
base = fresh(); e = st()['ears']
check(e['ok'] is True and e['tts'] is True and e['engine'] == 'fake' and e['silence'] == 0.5, 'the state says the Pi has ears and a voice', e)
b, ct = get('/mic.js', raw=True); check(b'registerProcessor' in b and 'javascript' in ct, 'the page can load the microphone reader', ct)

# ---------------- the name, then the request ----------------
m = Mic('aaaa1111'); ear = m.send(hush(0.5)); check(ear['state'] == 'idle' and ear['cue'] == 0 and ear['sent'] == 0 and ear['last'] >= base, 'an open microphone with nobody talking: idle', ear)
ear = m.say(500)
check(users(base) == [('go.', 'voice', 'en')] and ear['sent'] == 1 and ear['heard']['used'] and ear['heard']['why'] == 'name', '"Hey Juno, go." -> "go." reaches Juno', (users(base), ear))
wait(lambda: st()['mode'] == 'walking', label='walking'); check(juno(base)[-1]['text'] == 'OK, going.', 'and Juno acts on it', juno(base)[-1:])
ear = m.say(700); check(len(users(base)) == 1 and ear['heard']['text'] == 'What a nice day.' and not ear['heard']['used'] and ear['heard']['why'] == 'no name', 'a phrase without the name is not passed on', ear['heard'])
ear = m.say(800); check(users(base)[-1][0] == 'what is ahead?' and ear['heard']['why'] == 'name', '"Bruno" counts as the name here too', users(base)[-1:])

# ---------------- stop needs no name ----------------
c0 = ear['cut']; ear = m.say(600); check(users(base)[-1][0] == 'Stop.' and ear['heard']['why'] == 'stop' and ear['cut'] == c0 + 1, 'a plain "stop" is passed on, and the page is told to stop talking', (users(base)[-1:], ear))
wait(lambda: st()['mode'] == 'stopped', t=2, label='stopped'); check(st()['mode'] == 'stopped', 'the dog stops')
n = len(users(base)); ear = m.say(600); check(len(users(base)) == n and ear['heard']['why'] == 'stop again', 'the same stop heard again right after is not a second stop', ear['heard'])
ear = m.say(1800); check(len(users(base)) == n and ear['heard']['why'] == 'no name', '"stop saying that" is not a stop', ear['heard'])

# ---------------- only the name: Juno answers, and the next phrase is the request ----------------
time.sleep(3.0); q0 = ear['cue']; n = len(users(base)); ear = m.say(400)
check(ear['cue'] == q0 + 1 and ear['state'] == 'awake' and len(users(base)) == n and ear['heard']['why'] == 'name only', 'only the name: the page is told to answer "Yes?", and the Pi waits for the request', ear)
ear = m.say(1400, playing=True); check(len(users(base)) == n and ear['heard']['why'] == 'page speaking' and ear['state'] == 'awake', 'her own "Yes?", heard back through the microphone, is not the request', ear)
ear = m.say(900); check(users(base)[-1][0] == 'Go.' and ear['heard']['why'] == 'awake' and ear['state'] != 'awake', 'the next phrase is taken without the name', (users(base)[-1:], ear))
n = len(users(base)); ear = m.say(900); check(len(users(base)) == n and ear['heard']['why'] == 'no name', 'and only that one phrase', ear['heard'])
ear = m.say(400); code, r = post('/api/ear', {'sid': m.sid, 'flush': True}); check(r['ear']['state'] == 'idle', 'a tap on Talk with nothing said ends the waiting', r); ear = m.say(900); check(len(users(base)) == n, 'so the next phrase needs the name again', users(base)[n:])

# ---------------- the Talk button ----------------
q0 = m.ear['cue']; code, r = post('/api/ear', {'sid': m.sid, 'awake': True}); check(r['ear']['state'] == 'awake' and r['ear']['cue'] == q0 + 1 and 'last' in r['ear'], 'a tap on Talk: the Pi takes the next phrase without the name', r)
ear = m.say(1200); wait(lambda: st()['heading'] != 0, t=3, label='turned'); check(users(base)[-1][0] == 'Turn left.', 'and it does', users(base)[-1:])
post('/api/ear', {'sid': m.sid, 'awake': True}); m.send(tone(900, 0.5)); n = len(users(base)); code, r = post('/api/ear', {'sid': m.sid, 'flush': True})
wait(lambda: len(users(base)) == n + 1, t=2, label='flushed phrase'); check(users(base)[-1][0] == 'Go.', 'a second tap finishes the phrase without waiting for the pause', users(base)[-1:]); m.send(hush(0.8))
code, r = post('/api/ear', {'sid': 'nobody', 'awake': True}); check(r['ear']['state'] == 'off', 'a tap from a page whose microphone is not open does nothing', r)

# ---------------- Juno's own voice coming back through the microphone ----------------
base = fresh(); m = Mic('bbbb2222'); m.send(hush(0.3)); n = len(users(base))
ear = m.say(1300, secs=1.0, playing=True); check(len(users(base)) == n and ear['heard']['why'] == 'page speaking', 'Juno\'s own line heard back while it plays is not taken as the user', ear['heard'])
ear = m.say(1100, playing=True); check(users(base)[-1][0] == 'Hey Juno, stop.' and ear['heard']['why'] == 'stop', 'but "Hey Juno, stop" over her voice is', users(base)[-1:])
time.sleep(3.0); c0 = ear['cut']; ear = m.say(1600, playing=True); check(users(base)[-1][0] == 'faster.' and ear['cut'] == c0 + 1, 'a request over her voice: she stops talking and takes it', (users(base)[-1:], ear))
post('/api/ear', {'sid': m.sid, 'said': 'What a nice day.'}); post('/api/ear', {'sid': m.sid, 'awake': True}); n = len(users(base))
ear = m.say(700, playing=True); check(len(users(base)) == n and ear['heard']['why'] == 'page speaking', 'words the page says from its own store are known too', ear['heard'])
post('/api/ear', {'sid': m.sid, 'flush': True})

# ---------------- Chinese ----------------
base = fresh(); m = Mic('cccc3333'); ear = m.say(1000); wait(lambda: len(juno(base)) >= 1, label='Chinese answer')
check(users(base) == [('走吧。', 'voice', 'zh')] and juno(base)[-1]['text'] == '好，出发。', '"嘿，朱诺，走吧。" -> "走吧。", answered in Chinese', (users(base), juno(base)[-1:]))
ear = m.say(1500, secs=0.4); wait(lambda: st()['mode'] == 'stopped', t=2, label='停'); check(users(base)[-1][0] == '停。' and st()['mode'] == 'stopped', '"停。" stops the dog', users(base)[-1:])

# ---------------- words while the phrase is still being said ----------------
base = fresh(); m = Mic('dddd4444'); m.send(hush(0.3)); m.send(tone(500, 1.2), rt=1.0)
check(m.ear['state'] == 'hearing' and m.ear['partial'] == 'go.', 'while "Hey Juno, go." is being said, the page already gets "go."', m.ear)
m.send(hush(0.8), rt=1.0); wait(lambda: len(users(base)) == 1, t=3, label='then sent'); check(m.send(hush(0.1))['partial'] == '', 'and the line is cleared when the phrase ends')
m.send(tone(700, 1.2), rt=1.0); check(m.ear['state'] == 'hearing' and m.ear['partial'] == '', 'talk that is not for Juno is never shown', m.ear); m.send(hush(0.8))

# ---------------- pieces out of order; a second page ----------------
base = fresh(); m = Mic('eeee5555'); m.send(hush(0.3)); pcm = tone(500, 0.6); m.send(pcm); s1 = m.seq
for k in range(s1 - 5, s1 + 1): post(f'/api/audio?sid={m.sid}&seq={k}&p=0', body=pcm[:1600].tobytes())      # the same pieces again
m.send(hush(0.8)); wait(lambda: len(users(base)) == 1, t=3, label='one phrase'); time.sleep(0.5); check(users(base) == [('go.', 'voice', 'en')], 'pieces that arrive twice are not heard twice', users(base))
m2 = Mic('ffff6666'); m2.send(hush(0.3)); ear = m.send(hush(0.1)); check(ear['state'] == 'off' and ear['why'] == 'other' and m2.ear['state'] == 'idle', 'a second page takes over the listening; the first is told to stop', (ear, m2.ear))
code, r = post(f'/api/audio?sid={m2.sid}&seq=999999&p=0', body=b'\x00'*500_000); check(code == 413, 'a piece that is far too large is refused', code)

# ---------------- voice out ----------------
base = fresh(); wait(lambda: len(juno(base)) >= 0 and len([e for e in get('/api/state?since=0')['events'] if e['who'] == 'juno']) > 0, label='a line to speak')
line = [e for e in get('/api/state?since=0')['events'] if e['who'] == 'juno'][-1]; b, ct = get(f"/api/voice?id={line['id']}", raw=True); w = wave.open(io.BytesIO(b))
check(ct == 'audio/wav' and w.getframerate() == 16000 and w.getnchannels() == 1 and abs(w.getnframes()/16000 - (0.25 + 0.03*len(line['text']))) < 0.01, "Juno's line as sound", (ct, w.getnframes()))
try: get('/api/voice?id=999999'); check(False, 'unknown line')
except urllib.error.HTTPError as e: check(e.code == 404, 'a line that does not exist: 404')
code, b = post('/api/tts', {'text': 'Yes?', 'lang': 'en'}, raw=True); check(code == 200 and b[:4] == b'RIFF', "the page's own words as sound")
t0 = time.time(); code, b2 = post('/api/tts', {'text': 'Yes?', 'lang': 'en'}, raw=True); check(b2 == b and time.time() - t0 < 0.3, 'the same words again come from the store')
code, r = post('/api/tts', {'text': '  ', 'lang': 'en'}); check(code == 404, 'no words: no sound', (code, r))

# ---------------- the test log ----------------
log = [json.loads(l) for l in urllib.request.urlopen('http://127.0.0.1:8074/api/log').read().decode().strip().split('\n')]
base = fresh(); m = Mic('gggg7777'); m.say(700); m.say(500); time.sleep(0.3)
log = [json.loads(l) for l in urllib.request.urlopen('http://127.0.0.1:8074/api/log').read().decode().strip().split('\n')]; el = [(e['text'], e['used'], e['why']) for e in log if e.get('what') == 'ear' and e.get('ev') == 'heard']
check(el == [('What a nice day.', False, 'no name'), ('Hey Juno, go.', True, 'name')], 'in a test round, every heard phrase is in the log with what was done with it', el)

# ---------------- a Pi without ears ----------------
get, post = mk('http://127.0.0.1:8077'); e = get('/api/state?since=999999')['state']['ears']
check(e['ok'] is False and e['tts'] is False and 'sherpa-onnx is not installed' in e['why'], 'without the speech programs installed, the state says so', e)
code, r = post('/api/audio?sid=x&seq=1&p=0', body=tone(500, 0.1).tobytes()); check(r['ear']['state'] == 'off', 'and sound sent to it is not used', r)
try: get('/api/voice?id=1'); check(False, 'no voice')
except urllib.error.HTTPError as e2: check(e2.code == 404, 'and it has no voice')
print('\n' + ('ALL OK' if not fails else f'{len(fails)} FAILED: ' + '; '.join(fails))); sys.exit(1 if fails else 0)
