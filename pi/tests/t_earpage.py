"""The phone page with the Pi's own ears and voice (v0.6): a real browser whose microphone is a sound file, against the test dog with stand-in ears
(8074: JUNO_FAKE_LLM=1 JUNO_EARS=fake JUNO_DEBUG=1). In the stand-in a tone stands for a phrase (ears.FakeEngine.WORDS)."""
import json, os, re, sys, time, urllib.request, wave
import numpy as np
from playwright.sync_api import sync_playwright
H = os.path.dirname(os.path.abspath(__file__)); B = 'http://127.0.0.1:8074'
STUB = re.search(r'STUB = """(.*?)"""', open(os.path.join(H, 't_touch.py'), encoding='utf-8').read(), re.S).group(1)
SPY = """
window.__played = [];
(() => { const S = AudioBufferSourceNode.prototype.start; AudioBufferSourceNode.prototype.start = function(){ window.__played.push({d: this.buffer ? +this.buffer.duration.toFixed(3) : 0, rate: +this.playbackRate.value.toFixed(2), t: Date.now()}); return S.apply(this, arguments); };
  const g = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices); window.__gum = 0;       // the test tones must arrive unchanged: no noise or echo processing
  navigator.mediaDevices.getUserMedia = c => { window.__gum++; if (window.__denyMic) return Promise.reject(new DOMException('no', 'NotAllowedError')); return g({audio: {echoCancellation: false, noiseSuppression: false, autoGainControl: false}}); };
})();
"""
fails = []
def check(c, msg, extra=''):
    print(('ok   ' if c else 'FAIL ') + msg + (('   -> ' + str(extra)) if (extra != '' and not c) else ''))
    if not c: fails.append(msg)
def api(p, d=None):
    r = urllib.request.Request(B + p, data=None if d is None else json.dumps(d).encode(), headers={'Content-Type': 'application/json'}); return json.load(urllib.request.urlopen(r, timeout=8))
def wait(cond, t=8, label=''):
    t0 = time.time()
    while time.time() - t0 < t:
        try:
            if cond(): return True
        except Exception: pass
        time.sleep(0.1)
    check(False, 'timeout: ' + label); return False
def dur(text): return round(0.25 + 0.03*len(text), 3)      # how long the stand-in voice takes for a line

# ---- the microphone's sound: phrases at known times (seconds), silence in between. 48 kHz, as a phone gives it ----
PLAN = [(3.0, 500, 0.8), (8.0, 700, 0.8), (13.0, 600, 0.5), (18.0, 400, 0.6), (21.5, 1200, 0.6), (27.0, 1000, 0.8)]
SR = 48000; x = np.zeros(int(SR*33), np.float32)
for t0, hz, secs in PLAN:
    n = int(SR*secs); tt = np.arange(n)/SR; w = 0.3*np.sin(2*np.pi*hz*tt); k = 480; w[:k] *= np.linspace(0, 1, k); w[-k:] *= np.linspace(1, 0, k); x[int(SR*t0):int(SR*t0) + n] = w
WAV = os.path.join(H, 'shots', 'fake_mic.wav'); os.makedirs(os.path.dirname(WAV), exist_ok=True)
with wave.open(WAV, 'wb') as f: f.setnchannels(1); f.setsampwidth(2); f.setframerate(SR); f.writeframes((x*32767).astype('<i2').tobytes())

with sync_playwright() as p:
    b = p.chromium.launch(args=['--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream', f'--use-file-for-fake-audio-capture={WAV}%noloop', '--autoplay-policy=no-user-gesture-required'])
    def phone(init=''):
        ctx = b.new_context(viewport={'width': 390, 'height': 844}, device_scale_factor=2, has_touch=True, is_mobile=True, color_scheme='dark', locale='en-US', permissions=['microphone'])
        ctx.add_init_script(STUB + SPY + init); pg = ctx.new_page(); errs = []
        pg.on('pageerror', lambda e: errs.append(str(e))); pg.on('console', lambda m: errs.append(m.text) if m.type == 'error' and 'Failed to load resource' not in m.text else None)
        return ctx, pg, errs
    api('/api/reset', {})
    ctx, pg, errs = phone(); pg.goto(B + '/'); wait(lambda: pg.locator('.j').count() >= 1, label='page ready'); time.sleep(0.4)
    said = lambda: [s['text'] for s in pg.evaluate('window.__spoken') if not s.get('cancel')]
    played = lambda: pg.evaluate('window.__played')
    users = lambda: pg.locator('#log .u:not(.live)').all_inner_texts()
    junos = lambda: [t.split('\n')[0] for t in pg.locator('#log .j').all_inner_texts()]
    state = lambda: api('/api/state?since=999999')['state']
    def tap(q): pg.tap(q); time.sleep(0.25)
    check(pg.evaluate("document.querySelector('#earsW').hidden") is False and pg.inner_text('#talkT') == 'Hold to talk' and pg.evaluate('window.__gum') == 0, 'before the first touch: the switch for the Pi\'s ears is there, the microphone is not open yet', pg.inner_text('#talkT'))
    pg.touchscreen.tap(195, 430); T0 = time.time()
    wait(lambda: pg.inner_text('#talkT') == 'Say “Hey Juno”', t=5, label='the Pi starts listening')
    check(pg.inner_text('#talkS') == 'or tap to talk' and 'the Pi is listening' in pg.text_content('#micNote') and pg.evaluate("document.querySelector('#wakeW').hidden") is True, 'after the first touch the Pi listens: the big button says so, and the wake word switch is gone', (pg.inner_text('#talkS'), pg.text_content('#micNote')))
    tap('#testBtn'); tap('#testBtn'); check(pg.inner_text('#earsW') == 'Pi ears on', 'the switch shows it', pg.inner_text('#earsW')); tap('#testBtn'); tap('#testBtn')
    # "Hey Juno, go." at 3.0 s
    wait(lambda: users() == ['go.'], t=12, label='"Hey Juno, go." heard by the Pi'); dt = time.time() - T0
    check(users() == ['go.'], f'said into the microphone: "Hey Juno, go." -> the Pi passes "go." to Juno ({dt:.1f} s after the microphone opened; the phrase ends at 3.8 s)', users())
    wait(lambda: junos()[-1:] == ['OK, going.'] and any(abs(q['d'] - dur('OK, going.')) < 0.02 and q['rate'] == 1 for q in played()), t=5, label='the answer is played in the Pi\'s voice')
    check('OK, going.' not in said(), "Juno's answer is played as the Pi's sound, not by the phone's own voice", said()[-3:])
    check(state()['mode'] == 'walking', 'and the dog walks')
    # "What a nice day." at 8.0 s: not for Juno
    wait(lambda: pg.inner_text('#talkS') == 'Heard: “What a nice day.”', t=10, label='the heard line'); check(users() == ['go.'], 'talk without the name: shown as heard, not passed on', users())
    # "Stop." at 13.0 s
    wait(lambda: users()[-1:] == ['Stop.'], t=10, label='stop heard'); wait(lambda: state()['mode'] == 'stopped', t=3, label='stopped'); check(state()['mode'] == 'stopped', 'a plain "stop" needs no name')
    # "Hey Juno" at 18.0 s, then "Turn left." at 21.5 s
    n0 = len(played()); wait(lambda: pg.inner_text('#talkT') == 'Listening', t=10, label='only the name: listening')
    wait(lambda: any(abs(q['d'] - dur('Yes?')) < 0.02 and q['rate'] == 1 for q in played()[n0:]), t=3, label='"Yes?" in the Pi\'s voice')
    check(pg.locator('#talk.live').count() == 1 and pg.inner_text('#talkS') == 'Tap to finish' and pg.locator('.u.live').count() == 1 and 'Yes?' not in said(), 'only the name: Juno answers "Yes?" in the Pi\'s voice and the page shows that she listens', (pg.inner_text('#talkS'), said()[-2:]))
    wait(lambda: users()[-1:] == ['Turn left.'], t=8, label='the request after the name'); check(pg.locator('#talk.live').count() == 0 or wait(lambda: pg.locator('#talk.live').count() == 0, t=2, label='back to waiting'), 'the next phrase is the request')
    wait(lambda: junos()[-1:] == ['Turning left.'], t=4, label='turning')
    # Chinese at 27.0 s
    wait(lambda: users()[-1:] == ['走吧。'], t=10, label='Chinese heard'); wait(lambda: junos()[-1:] == ['好，出发。'] and any(abs(q['d'] - dur('好，出发。')) < 0.02 for q in played()), t=5, label='Chinese answer played')
    check(junos()[-1:] == ['好，出发。'], 'Chinese is heard and answered without changing the page language', junos()[-1:])
    # the Talk button (the sound file is over: silence from here on)
    time.sleep(1.0); n0 = len(played()); tap('#talk'); wait(lambda: len(played()) > n0, t=3, label='the button\'s name in the Pi\'s voice'); q = played()[-1]
    check(q['rate'] == 1.12 and 'Talk. Say Hey Juno' not in ' '.join(said()), "touching a button: its name is read in the Pi's voice too, a little faster and higher", (q, said()[-2:]))
    n0 = len(played()); tap('#talk'); wait(lambda: pg.inner_text('#talkT') == 'Listening', t=3, label='tap: listening'); wait(lambda: any(abs(q['d'] - dur('Yes?')) < 0.02 for q in played()[n0:]), t=3, label='tap: "Yes?"')
    check(True, 'a second tap on Talk: the Pi takes the next phrase without the name'); tap('#talk'); wait(lambda: pg.inner_text('#talkT') == 'Say “Hey Juno”', t=3, label='tap again: finished'); check(pg.locator('.u.live').count() == 0, 'a tap while it listens ends the listening')
    tap('#cStop'); wait(lambda: state()['mode'] == 'stopped', t=3, label='Stop button'); check(users()[-1:] == ['stop'], 'the Stop button works as before', users()[-1:])
    # the switch
    time.sleep(1.2); tap('#testBtn'); tap('#testBtn'); tap('#earsW'); tap('#earsW'); time.sleep(0.5)
    check(pg.inner_text('#earsW') == 'Pi ears off' and pg.inner_text('#talkT') == 'Hold to talk' and pg.evaluate("document.querySelector('#wakeW').hidden") is False, "switched off: back to the phone's own listening", (pg.inner_text('#earsW'), pg.inner_text('#talkT')))
    n0 = len(said()); tap('#clear'); time.sleep(0.4); check(len(said()) > n0, "and the phone's own voice reads the buttons again", said()[n0:])
    g0 = pg.evaluate('window.__gum'); tap('#earsW'); tap('#earsW'); wait(lambda: pg.inner_text('#earsW') == 'Pi ears on' and pg.inner_text('#talkT') == 'Say “Hey Juno”', t=4, label='switched on again'); check(pg.evaluate('window.__gum') == g0 + 1, 'switched on again: the microphone is opened again')
    pg.reload(); wait(lambda: pg.locator('.j').count() >= 1, label='page ready again'); pg.touchscreen.tap(195, 430); wait(lambda: pg.inner_text('#talkT') == 'Say “Hey Juno”', t=5, label='listening after a reload'); check(True, 'the choice is kept when the page is opened again')
    time.sleep(1.2); log = [json.loads(l) for l in urllib.request.urlopen(B + '/api/log').read().decode().strip().split('\n')]
    check(any(e.get('what') == 'ears' and e.get('ev') == 'start' and e.get('worklet') is True and e.get('rate') for e in log) and any(e.get('what') == 'hello' and e.get('ears') is True for e in log), 'the test log says the page passes its microphone on (audio worklet)', [e for e in log if e.get('what') == 'ears'][:2])
    check(errs == [], 'no errors on the page', errs); ctx.close()
    # a second page takes over; the microphone refused
    ctx, pg, errs = phone(); pg.goto(B + '/'); wait(lambda: pg.locator('.j').count() >= 1, label='first page'); pg.touchscreen.tap(195, 430); wait(lambda: pg.inner_text('#talkT') == 'Say “Hey Juno”', t=5, label='first page listening')
    ctx2, pg2, errs2 = phone(); pg2.goto(B + '/'); wait(lambda: pg2.locator('.j').count() >= 1, label='second page'); pg2.touchscreen.tap(195, 430); wait(lambda: pg2.inner_text('#talkT') == 'Say “Hey Juno”', t=5, label='second page listening')
    wait(lambda: pg.inner_text('#talkT') == 'Hold to talk', t=4, label='the first page stops')
    check(pg.inner_text('#talkT') == 'Hold to talk' and any('Another phone or computer' in t for t in [s['text'] for s in pg.evaluate('window.__spoken') if not s.get('cancel')]), 'a second page takes over the listening: the first goes back to its own and says so', pg.inner_text('#talkT'))
    time.sleep(1.5); check(pg.inner_text('#talkT') == 'Hold to talk' and pg2.inner_text('#talkT') == 'Say “Hey Juno”', 'and they do not take it back from each other'); ctx.close(); ctx2.close()
    ctx, pg, errs = phone('window.__denyMic = true;'); pg.goto(B + '/'); wait(lambda: pg.locator('.j').count() >= 1, label='page, microphone refused'); pg.touchscreen.tap(195, 430); time.sleep(1.5)
    check(pg.inner_text('#talkT') == 'Hold to talk' and pg.evaluate('window.__gum') == 1 and any('microphone is not allowed' in s['text'] for s in pg.evaluate('window.__spoken') if not s.get('cancel')), "the microphone is refused: the page says so, asks once, and keeps to the phone's own listening", pg.inner_text('#talkT'))
    check(errs == [], 'no errors (microphone refused)', errs); ctx.close(); b.close()
print('\n' + ('ALL OK' if not fails else f'{len(fails)} FAILED: ' + '; '.join(fails))); sys.exit(1 if fails else 0)
