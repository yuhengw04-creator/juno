"""Touch-to-hear and voice-input test: a phone-sized touch browser against the local fixed-line brain (port 8077), or against the preview build.
Speech output is replaced by a recorder and speech recognition by a stand-in, so the test reads exactly what the page said and decides what it "heard"."""
import json, os, sys, time, urllib.request
from playwright.sync_api import sync_playwright

B = 'http://127.0.0.1:8077'
PREVIEW = os.environ.get('JUNO_PREVIEW_URL')           # e.g. http://127.0.0.1:8090/_frame.html : test the preview build instead of the served page
URL = PREVIEW or B + '/'
PG = [None]                                            # the page under test (the preview keeps its state inside the page)
STUB = """
window.__spoken = [];
(() => {
  const live = new Set();
  const S = {get speaking(){ return live.size > 0; }, pending: false,
    speak(u){ window.__spoken.push({text: u.text, lang: u.lang, rate: u.rate}); live.add(u); u.onstart && u.onstart();
      u.__t = setTimeout(() => { if (live.delete(u)) u.onend && u.onend(); }, window.__speechMs || 250); },
    cancel(){ window.__spoken.push({cancel: true}); for (const u of [...live]){ clearTimeout(u.__t); live.delete(u); u.onerror && u.onerror({error: 'interrupted'}); } }, getVoices(){ return []; }};
  Object.defineProperty(window, 'speechSynthesis', {value: S, configurable: true});
  window.SpeechSynthesisUtterance = function(t){ this.text = t; this.lang = ''; this.rate = 1; this.pitch = 1; };
  // a stand-in for the browser's speech recognition: the test decides what it hears
  // Like Chrome: in a continuous session the finished phrases stay in the result list and resultIndex points at the one that changed.
  window.__sr = {starts: 0, stops: 0, aborts: 0, last: null, deny: false, startMs: 0, deaf: false};
  class FakeSR {
    constructor(){ this.continuous = false; this.interimResults = false; this.lang = ''; this._on = false; this._fin = []; this._l = {}; window.__sr.last = this; }
    addEventListener(n, f){ (this._l[n] = this._l[n] || []).push(f); }
    _emit(n, ev){ ev = ev || {}; if (this['on' + n]) this['on' + n](ev); for (const f of this._l[n] || []) f(ev); }
    start(){ window.__sr.starts++; if (window.__sr.deny){ setTimeout(() => { this._emit('error', {error: 'not-allowed'}); this._emit('end'); }, 20); return; } this._on = true;
      setTimeout(() => { if (this._on) this._emit('start'); }, window.__sr.startMs || 0); }
    stop(){ window.__sr.stops++; if (!this._on) return; this._on = false; setTimeout(() => { this._emit('end'); }, 40); }
    abort(){ window.__sr.aborts++; if (!this._on) return; this._on = false; setTimeout(() => { this._emit('error', {error: 'aborted'}); this._emit('end'); }, 20); }
    drop(err){ if (!this._on) return; this._on = false; if (err) this._emit('error', {error: err}); this._emit('end'); }   // the recognizer ends by itself
    hear(text, final){ if (!this._on || window.__sr.deaf) return; const res = this._fin.map(t => Object.assign([{transcript: t}], {isFinal: true})); res.push(Object.assign([{transcript: text}], {isFinal: !!final}));
      this._emit('result', {resultIndex: res.length - 1, results: res});
      if (final){ if (this.continuous) this._fin.push(text); else { this._on = false; setTimeout(() => { this._emit('end'); }, 40); } } }
  }
  if (!window.__noSR){ window.SpeechRecognition = FakeSR; window.webkitSpeechRecognition = FakeSR; } else { delete window.SpeechRecognition; delete window.webkitSpeechRecognition; }
})();
"""
fails = []
def check(c, msg, extra=''):
    print(('ok   ' if c else 'FAIL ') + msg + (('   -> ' + str(extra)) if (extra != '' and not c) else ''))
    if not c: fails.append(msg)
def api(p, d=None):
    if PREVIEW:
        if PG[0] is None or p == '/api/reset': return {}          # every preview page starts fresh
        return PG[0].evaluate("([p, d]) => fetch(p, d == null ? undefined : {method: 'POST', body: JSON.stringify(d)}).then(r => r.json())", [p, d])
    if d is None: return json.load(urllib.request.urlopen(B + p, timeout=5))
    r = urllib.request.Request(B + p, data=json.dumps(d).encode(), headers={'Content-Type': 'application/json'})
    return json.load(urllib.request.urlopen(r, timeout=5))
SEEN = {}                                              # the brain only keeps its last 400 events: remember the user lines already seen, so the count never goes down
def users():      # what the brain has received from the user so far
    if PREVIEW: return PG[0].evaluate("window.__juno.events().filter(e => e.who === 'user').map(e => e.text)")
    for e in api('/api/state?since=0')['events']:
        if e['who'] == 'user': SEEN[e['id']] = e['text']
    return [SEEN[k] for k in sorted(SEEN)]
def state():
    if PREVIEW: return PG[0].evaluate("window.__juno.snapshot()")
    return api('/api/state?since=999999')['state']
def wait(cond, t=8, label=''):
    t0 = time.time()
    while time.time() - t0 < t:
        if cond(): return True
        time.sleep(0.15)
    check(False, 'timeout: ' + label); return False

with sync_playwright() as p:
    b = p.chromium.launch()
    def phone(init='', ua=None):
        ctx = b.new_context(viewport={'width': 390, 'height': 844}, device_scale_factor=2, has_touch=True, is_mobile=True, color_scheme='dark', locale='en-US', **({'user_agent': ua} if ua else {}))
        ctx.add_init_script(init + STUB); pg = ctx.new_page(); PG[0] = pg; errs = []
        pg.on('console', lambda m: errs.append(m.text) if m.type == 'error' else None); pg.on('pageerror', lambda e: errs.append(str(e)))
        return ctx, pg, errs, ctx.new_cdp_session(pg)
    def tools(pg, cdp):
        spoken = lambda: pg.evaluate('window.__spoken')
        new_spoken = lambda n: [s for s in spoken()[n:] if 'text' in s and s['text'].strip()]
        texts = lambda n=0: [s['text'] for s in new_spoken(n)]
        ui = lambda n=0: [x['text'] for x in new_spoken(n) if x['rate'] > 1]      # only what the page voice said (not Juno)
        mark = lambda: len(spoken())
        def center(sel):
            r = pg.locator(sel).bounding_box(); return r['x'] + r['width']/2, r['y'] + r['height']/2
        def tap(sel): pg.tap(sel); time.sleep(0.25)
        def touch(kind, x=None, y=None):
            cdp.send('Input.dispatchTouchEvent', {'type': kind, 'touchPoints': [] if x is None else [{'x': x, 'y': y}]}); time.sleep(0.12)
        sr = lambda: pg.evaluate('({starts: window.__sr.starts, stops: window.__sr.stops, aborts: window.__sr.aborts, cont: window.__sr.last && window.__sr.last.continuous, lang: window.__sr.last && window.__sr.last.lang})')
        hear = lambda text, final=False: pg.evaluate('([t, f]) => window.__sr.last.hear(t, f)', [text, final])
        return spoken, new_spoken, texts, ui, mark, center, tap, touch, sr, hear

    # ---------------- phone, touch: buttons ----------------
    api('/api/reset', {})
    ctx, pg, errs, cdp = phone(); spoken, new_spoken, texts, ui, mark, center, tap, touch, sr, hear = tools(pg, cdp)
    pg.goto(URL); wait(lambda: pg.locator('#conn.on').count() == 1, label='page connected')
    wait(lambda: pg.locator('.j').count() >= 1, label='startup line on screen'); time.sleep(0.4)
    check(texts() == [], 'silent before the first touch (browsers block speech until then)', texts())
    check(pg.locator('#txt').is_hidden() and pg.locator('#talk').is_visible(), 'no message box on the main screen; the talk button is there')

    # 1. first touch on an empty part of the screen: Juno's waiting line, then how the controls work
    pg.touchscreen.tap(195, 430); time.sleep(0.3)
    s = new_spoken(0)
    check(len(s) == 2 and s[0]['text'].startswith('Juno is ready') and s[0]['rate'] == 1 and 'Hold to talk' in s[1]['text'] and 'Stop is the lowest button' in s[1]['text'] and s[1]['rate'] > 1, 'first touch: Juno line (her voice), then where the controls are (page voice)', s)

    # 2. first tap on Go only reads it
    n = mark(); u0 = len(users()); tap('#cGo')
    check(ui(n) == ['Go. Tap again to use it'], 'Go, first tap: reads the name', texts(n))
    check(pg.locator('#cGo.armed').count() == 1, 'Go shows the "ready" outline')
    check(len(users()) == u0 and state()['mode'] == 'stopped', 'Go, first tap: nothing sent, Juno still stopped')
    # 3. second tap uses it
    n = mark(); tap('#cGo'); wait(lambda: state()['mode'] == 'walking', label='walking after second tap')
    check(users()[-1] == 'go', 'Go, second tap: "go" sent')
    wait(lambda: 'OK, going.' in texts(n), label='Juno answers aloud'); check(ui(n) == [], 'second tap does not read the name again', texts(n))
    # 4. Stop on the first tap
    n = mark(); tap('#cStop'); wait(lambda: state()['mode'] == 'stopped', t=3, label='stopped after ONE tap on Stop')
    check(ui(n) == ['Stop'] and users()[-1] == 'stop', 'Stop: one tap reads it and stops', texts(n))
    wait(lambda: 'OK, stopped.' in texts(n), label='Juno confirms the stop')
    tag = pg.evaluate("(() => { const t = [...document.querySelectorAll('.meta i')]; return {n: t.length, maxH: Math.max(0, ...t.map(e => e.getBoundingClientRect().height)), bg: t.map(e => getComputedStyle(e).backgroundColor)}; })()")
    check(tag['n'] >= 2 and tag['maxH'] < 22 and all(b == 'rgba(0, 0, 0, 0)' for b in tag['bg']), 'the small action tags under Juno\'s lines stay small (they must not pick up a button style)', tag)
    check(pg.inner_text('#connT') == ('preview · fixed lines' if PREVIEW else 'fake'), 'header says which brain is answering', pg.inner_text('#connT'))
    # 5. status reads itself
    n = mark(); tap('#status'); check(ui(n) == ['Status: stopped. Ahead: clear for 4 meters. Pace 3 of 5.'], 'status card reads the state and the pace', texts(n))
    check(pg.inner_text('#sub') == 'Nothing within 4 m', 'status card shows a plain sentence', pg.inner_text('#sub'))
    # 6. arming one button drops the other
    n = mark(); u0 = len(users()); tap('#cGo'); tap('#cOver')
    check(pg.locator('#cOver.armed').count() == 1 and pg.locator('#cGo.armed').count() == 0 and len(users()) == u0, 'tap Go then another button: only the last one is ready, nothing sent')
    check(ui(n) == ['Go. Tap again to use it', 'I know, go on. Tap again to use it'], 'both names were read', texts(n))
    # 7. the "ready" state times out
    n = mark(); tap('#cRep'); check(ui(n) == ['Repeat what Juno said'], 'Repeat, first tap (hint no longer added after three times)', texts(n))
    time.sleep(6.3); check(pg.locator('.armed').count() == 0, 'ready state ends after 6 s')
    n = mark(); tap('#cRep'); check(ui(n) == ['Repeat what Juno said'], 'after the timeout a tap reads again instead of acting', texts(n))
    n = mark(); tap('#cRep'); s = new_spoken(n); check(len(s) == 1 and s[0]['text'] == 'OK, stopped.' and s[0]['rate'] == 1, "Repeat, second tap: Juno's last line again, in her voice", s)
    # 8. slide a finger across the buttons
    n = mark(); u0 = len(users()); lx, ly = center('#cSlow'); gx, gy = center('#cGo'); fx, fy = center('#cFast'); rx, ry = center('#cRep'); tx, ty = center('#talk'); sx, sy = center('#cStop')
    touch('touchStart', lx, ly); touch('touchMove', gx, gy); touch('touchMove', fx, fy); touch('touchMove', rx, ry); touch('touchMove', tx, ty); touch('touchMove', sx, sy); touch('touchMove', tx, ty); touch('touchEnd')
    time.sleep(0.4)
    check(ui(n) == ['Slower', 'Go', 'Faster', 'Repeat what Juno said', 'Hold to talk. Hold it, speak, then let go. Or tap it again and speak.', 'Stop', 'Hold to talk. Hold it, speak, then let go. Or tap it again and speak.'], 'sliding reads each control the finger crosses', ui(n))
    check(len(users()) == u0 and state()['mode'] == 'stopped' and sr()['starts'] == 0, 'sliding sends nothing and does not open the microphone')
    tap('#cOver'); tap('#cOver'); wait(lambda: len(users()) == u0 + 1, t=3, label='button used after sliding'); tap('#cStop'); wait(lambda: state()['mode'] == 'stopped', t=3, label='stop')
    # 9. test controls
    n = mark(); tap('#testBtn'); check(ui(n) == ['Test controls, closed'] and pg.locator('#test').is_hidden(), 'Test: first tap reads, stays closed', texts(n))
    n = mark(); tap('#testBtn'); check(pg.locator('#test').is_visible() and ui(n) == ['Test controls, open'] and pg.inner_text('#testBtn') == 'Done', 'Test: second tap opens it and says so', ui(n))
    tap('#cGo'); tap('#cGo'); wait(lambda: state()['mode'] == 'walking', label='walking')
    n = mark(); tap('#cFast'); check(ui(n) == ['Faster'] and state()['pace'] == 3, 'Faster, first tap: reads the name, pace unchanged', ui(n))
    tap('#cFast'); wait(lambda: state()['pace'] == 4, t=3, label='Faster, second tap: one step up'); wait(lambda: 'OK, a little faster.' in texts(n), t=3, label='Juno confirms the faster pace')
    check(pg.inner_text('#paceT') == 'Pace 4/5', 'the card shows the pace', pg.inner_text('#paceT'))
    n = mark(); tap('[data-ob="1.5"]'); check(ui(n) == ['Put an obstacle at 1.5 meters'], 'obstacle button reads itself', texts(n))
    tap('[data-ob="1.5"]'); wait(lambda: state()['hold'], t=6, label='safety hold at 1 m')
    wait(lambda: any(t.startswith('Stopping.') for t in texts(n)), label='Juno explains the stop aloud')
    n = mark(); tap('#cFast'); tap('#cFast'); wait(lambda: "Not now. It isn't safe to speed up." in texts(n), t=3, label='Faster is refused while something is within 1 m'); check(state()['pace'] == 4, 'and the pace did not change')
    n = mark(); tap('#sensor'); check(ui(n) == ['Sensor, on'], 'switch reads its state', texts(n))
    n = mark(); tap('#status'); check(ui(n) == ['Status: holding for safety. Ahead: something at 1 meter. Pace 4 of 5.'], 'status while holding', texts(n))
    check(pg.inner_text('#word') == 'Holding' and pg.inner_text('#sub').startswith('Something 1.0 m ahead'), 'status card while holding', pg.inner_text('#sub'))
    # 10. Chinese
    tap('#lang'); n = mark(); tap('#lang'); s = [x for x in new_spoken(n) if x['rate'] > 1]
    check(len(s) == 1 and s[0]['text'] == '语言，中文' and s[0]['lang'] == 'zh-CN', 'language switch speaks Chinese with a Chinese voice', s)
    check(pg.inner_text('#cGo') == '走' and pg.inner_text('#cRep') == '再说一遍' and pg.inner_text('#word') == '停住' and pg.inner_text('#talkT') == '按住说话' and pg.inner_text('#cStop') == '停', 'buttons and status are in Chinese')
    n = mark(); tap('#status'); check(ui(n) == ['状态：为了安全停住了。前方1 米有东西。速度第 4 档，共 5 档。'], 'status in Chinese', texts(n))
    n = mark(); tap('#sensor'); check(ui(n) == ['传感器，开'], 'switch in Chinese', texts(n))
    n = mark(); u0 = len(users()); tap('#cOver'); tap('#cOver'); wait(lambda: len(users()) == u0 + 1, t=3, label='Chinese phrase sent')
    check(users()[-1] == '我知道，继续走', 'Chinese button sends the Chinese phrase', users()[-1])
    wait(lambda: state()['override'], t=4, label='override accepted')
    # 11. a line in the conversation reads itself
    wait(lambda: pg.locator('.j p').last.inner_text() == '好，继续。我会走慢一点。', t=4, label='the reply is on the page'); time.sleep(0.5)
    n = mark(); pg.locator('.j').last.tap(); time.sleep(0.3); s = new_spoken(n)
    check(len(s) >= 1 and s[0]['rate'] == 1 and s[0]['text'] == pg.locator('.j p').last.inner_text(), 'touching a Juno line reads it again', s)
    tap('#lang'); tap('#lang'); check(pg.inner_text('#cGo') == 'Go', 'back to English')
    # 12. touch-to-hear off: one tap acts
    tap('#hear'); n = mark(); tap('#hear'); check(ui(n) == ['Touch to hear, off'] and pg.inner_text('#hear') == 'Touch to hear off', 'touch-to-hear can be turned off', texts(n))
    n = mark(); u0 = len(users()); tap('#cStop'); wait(lambda: len(users()) == u0 + 1, t=3, label='with it off, one tap acts')
    u0 = len(users()); tap('#cGo'); wait(lambda: len(users()) == u0 + 1, t=3, label='with it off, Go acts on one tap')
    check(not any(t in ('Go', 'Stop') or 'Tap again' in t for t in texts(n)), 'with it off the page does not read button names', texts(n))
    n = mark(); tap('#hear'); check(ui(n) == ['Touch to hear, on'], 'one tap turns it back on and says so', texts(n))
    pg.reload(); wait(lambda: pg.locator('#conn.on').count() == 1, label='reloaded'); check(pg.text_content('#hear') == 'Touch to hear on', 'setting survives a reload', pg.text_content('#hear'))
    # 13. a press with no touch before it (keyboard, VoiceOver, TalkBack) acts at once
    tap('#cStop'); wait(lambda: state()['mode'] == 'stopped', t=3, label='stop'); api('/api/world', {'clear': True}); time.sleep(0.5)
    u0 = len(users()); pg.evaluate("document.querySelector('#cGo').click()"); wait(lambda: len(users()) == u0 + 1, t=3, label='screen-reader style press acts at once')
    check(users()[-1] == 'go', 'screen-reader style press sent "go" without a second tap')
    check(errs == [], 'no errors in the page', errs)
    ctx.close()

    # ---------------- phone, touch: talking ----------------
    api('/api/reset', {})
    ctx, pg, errs, cdp = phone(); spoken, new_spoken, texts, ui, mark, center, tap, touch, sr, hear = tools(pg, cdp)
    pg.goto(URL); wait(lambda: pg.locator('.j').count() >= 1, label='fresh page ready'); time.sleep(0.4)
    check(pg.inner_text('#talkT') == 'Hold to talk' and pg.inner_text('#talkS') == 'Let go to send', 'talk button says how to use it', pg.inner_text('#talkT'))
    tx, ty = center('#talk')
    # tap once: reads, does not listen
    u0 = len(users()); tap('#talk')
    check(ui() == ['Hold to talk. Hold it, speak, then let go. Or tap it again and speak.'] and sr()['starts'] == 0 and len(users()) == u0, 'talk, first tap: reads how it works, microphone stays closed', ui())
    # tap again: listens until a pause
    n = mark(); tap('#talk'); x = sr()
    check(x['starts'] == 1 and x['cont'] is False and x['lang'] == 'en-US' and pg.locator('#talk.live').count() == 1 and pg.inner_text('#talkT') == 'Listening' and pg.inner_text('#talkS') == 'Tap to finish', 'talk, second tap: listening (stops by itself after a pause)', x)
    check(pg.locator('.u.live').count() == 1 and ui(n) == [], 'a bubble shows what is being heard; the page stays quiet while the microphone is open', ui(n))
    hear('what is', False); time.sleep(0.15); check(pg.inner_text('.u.live') == 'what is', 'words appear while they are spoken', pg.inner_text('.u.live'))
    hear("what is ahead", True); wait(lambda: len(users()) == u0 + 1, t=3, label='sent when the phrase ends')
    check(users()[-1] == 'what is ahead' and pg.locator('.u.live').count() == 0 and pg.locator('#talk.live').count() == 0, 'the phrase was sent and the button is back to normal', users()[-1])
    wait(lambda: 'The next four meters are clear.' in texts(n), label='Juno answers the spoken question')
    # hold: listens while held, sends on release
    n = mark(); u0 = len(users()); s0 = sr()['starts']
    touch('touchStart', tx, ty); time.sleep(0.2); check(sr()['starts'] == s0, 'hold: nothing happens in the first moment (a tap must stay a tap)')
    time.sleep(0.45); x = sr(); check(x['starts'] == s0 + 1 and x['cont'] is True and pg.inner_text('#talkS') == 'Let go to send', 'hold: listening while the finger stays down', x)
    hear('go', False); time.sleep(0.15); touch('touchEnd'); wait(lambda: len(users()) == u0 + 1, t=3, label='hold: sent on release')
    time.sleep(0.7); check(users()[-1] == 'go' and sr()['starts'] == s0 + 1 and pg.locator('#talk.live').count() == 0, 'hold: sent once, and letting go does not start listening again', (users()[-1], sr()))
    wait(lambda: state()['mode'] == 'walking', t=4, label='walking after the spoken "go"'); check(ui(n) == [], 'hold: the page voice stayed out of the way', ui(n))
    # holding and saying nothing
    n = mark(); u0 = len(users()); touch('touchStart', tx, ty); time.sleep(1.9); touch('touchEnd'); time.sleep(0.4)
    check(len(users()) == u0 and ui(n) == ['I did not hear anything'], 'hold with no speech: nothing sent, says so', ui(n))
    # Juno waits while the microphone is open, then speaks
    time.sleep(0.6); n = mark(); touch('touchStart', tx, ty); time.sleep(0.6); check(pg.locator('#talk.live').count() == 1, 'microphone open')
    api('/api/world', {'front_m': 0.9}); wait(lambda: state()['hold'], t=4, label='safety hold while the user is talking'); time.sleep(0.9)
    check(texts(n) == [], 'Juno does not talk over the user while the microphone is open', texts(n))
    hear('I know go on', False); touch('touchEnd'); wait(lambda: any(t.startswith('Stopping.') for t in texts(n)), t=3, label='Juno speaks as soon as the microphone closes')
    wait(lambda: state()['override'], t=4, label='the spoken override was accepted')
    # a line of Juno's that gets cut short is said again afterwards (by a button name, or by the user starting to talk)
    pg.evaluate('window.__speechMs = 3000'); tap('#cStop'); wait(lambda: state()['mode'] == 'stopped', t=3, label='stop'); wait(lambda: 'OK, stopped.' in texts(n), t=3, label='Juno starts to confirm')
    n = mark(); tap('#status'); s = new_spoken(n)
    check(len(s) == 2 and s[0]['rate'] > 1 and s[0]['text'].startswith('Status:') and s[1]['text'] == 'OK, stopped.' and s[1]['rate'] == 1, 'a button name cuts in, then Juno says her interrupted line again', s)
    n = mark(); touch('touchStart', tx, ty); time.sleep(0.6); hear('what is ahead', False); time.sleep(0.2); check(texts(n) == [], 'starting to talk silences Juno at once', texts(n))
    touch('touchEnd'); wait(lambda: 'OK, stopped.' in texts(n), t=3, label='her interrupted line comes back after the user has spoken'); pg.evaluate('window.__speechMs = 250'); time.sleep(0.8); api('/api/world', {'clear': True})
    # Stop wins over an open microphone
    tap('#talk'); tap('#talk'); time.sleep(0.2); hear('keep going', False); u0 = len(users()); tap('#cStop'); wait(lambda: len(users()) == u0 + 1, t=3, label='stop sent')
    time.sleep(0.4); check(users()[-1] == 'stop' and 'keep going' not in users() and pg.locator('#talk.live').count() == 0, 'Stop while listening: stops, and the half-said phrase is dropped', users()[-2:])
    # a screen reader or keyboard press starts listening at once
    s0 = sr()['starts']; pg.evaluate("document.querySelector('#talk').click()"); time.sleep(0.2); check(sr()['starts'] == s0 + 1 and pg.locator('#talk.live').count() == 1, 'screen-reader style press on talk: listening at once')
    pg.evaluate("document.querySelector('#talk').click()"); time.sleep(0.3); check(pg.locator('#talk.live').count() == 0, 'and a second press ends it')
    # extra button cases on this fresh page: shaky fingers, quick double tap, lost connection
    gx, gy = center('#cGo'); n = mark(); u0 = len(users())
    touch('touchStart', gx, gy); touch('touchMove', gx + 4, gy + 3); touch('touchEnd'); time.sleep(0.3)
    check(ui(n) == ['Go. Tap again to use it'] and len(users()) == u0, 'shaky first tap: reads once, does not act', ui(n))
    touch('touchStart', gx + 2, gy); touch('touchMove', gx - 3, gy + 4); touch('touchEnd'); wait(lambda: len(users()) == u0 + 1, t=3, label='shaky second tap acts')
    tap('#cStop'); wait(lambda: state()['mode'] == 'stopped', t=3, label='stop'); api('/api/world', {'clear': True})
    u0 = len(users()); pg.tap('#cGo'); pg.tap('#cGo'); wait(lambda: len(users()) >= u0 + 1, t=3, label='double tap acts'); time.sleep(0.6)
    check(len(users()) == u0 + 1, 'quick double tap sends the command exactly once', users()[u0:])
    tap('#cStop'); wait(lambda: state()['mode'] == 'stopped', t=3, label='stop')
    n = mark(); pg.evaluate("(() => { window.__f = window.fetch; window.fetch = () => Promise.reject(new Error('cut')); })()"); wait(lambda: 'Lost the connection to Juno' in texts(n), t=4, label='says when the connection is lost')
    check(pg.inner_text('#connT') == 'offline', 'shows offline')
    pg.evaluate('(() => { window.fetch = window.__f; })()'); wait(lambda: 'Connected to Juno again' in texts(n), t=4, label='says when the connection is back')
    check(errs == [] or all('ERR_FAILED' in e or 'Failed to load' in e for e in errs), 'no script errors (talking page)', errs)
    ctx.close()

    # ---------------- phone, touch: wake word ----------------
    api('/api/reset', {})
    ctx, pg, errs, cdp = phone(); spoken, new_spoken, texts, ui, mark, center, tap, touch, sr, hear = tools(pg, cdp)
    pg.goto(URL); wait(lambda: pg.locator('.j').count() >= 1, label='wake page ready'); time.sleep(0.4)
    wnote = lambda: pg.text_content('#wakeNote')
    def quiet(gap=0.75):                                   # wait until the page has said nothing for a moment
        t0 = last = time.time()
        while time.time() - t0 < 8:
            if pg.evaluate('speechSynthesis.speaking'): last = time.time()
            elif time.time() - last >= gap: return
            time.sleep(0.05)
    def phrase(text):                                      # a phrase the way a recognizer delivers it: a guess first, then the finished text
        hear(text, False); time.sleep(0.12); hear(text, True); time.sleep(0.15)
    def reply(n, text, t=4): wait(lambda: text in texts(n), t=t, label='Juno says: ' + text); quiet()
    tap('#testBtn'); tap('#testBtn'); quiet()
    check(pg.inner_text('#wakeW') == 'Wake word off' and sr()['starts'] == 0 and wnote() == '', 'wake word starts off: the microphone is closed', (pg.inner_text('#wakeW'), sr()))
    n = mark(); tap('#wakeW'); check((ui(n) or [''])[0].startswith('Wake word, off') and sr()['starts'] == 0, 'wake switch, first tap: reads its state', ui(n))
    n = mark(); tap('#wakeW'); x = sr()
    check(x['starts'] == 1 and x['cont'] is True and x['lang'] == 'en-US', 'wake switch, second tap: one open microphone stream', x)
    check(pg.inner_text('#wakeW') == 'Wake word on' and pg.inner_text('#talkT') == 'Say “Hey Juno”' and pg.inner_text('#talkS') == 'or hold to talk' and 'listening' in wnote(), 'the switch, the talk button and the note show it', (pg.inner_text('#talkT'), wnote()))
    check(ui(n) == ['Wake word, on. Say Hey Juno, then what you want. Stop works without the name.'], 'and the page says how to use it', ui(n)); quiet()
    # other talk is ignored
    u0 = len(users()); phrase('what a nice day'); time.sleep(0.3)
    check(len(users()) == u0 and 'what a nice day' in wnote() and 'not used' in wnote(), 'talk that does not start with the name is ignored', wnote())
    check(pg.inner_text('#talkS') == 'Heard: “what a nice day”', 'the big button shows what was heard and not used', pg.inner_text('#talkS'))
    phrase('you know what I mean'); phrase('gonna go now'); phrase('do you know the way'); time.sleep(0.3); check(len(users()) == u0, 'everyday phrases that sound a little like the name do not count', users()[u0:])
    phrase('I think Juno is cute'); time.sleep(0.3); check(len(users()) == u0, 'the name in the middle of a sentence does not count', users()[u0:])
    # the name and the request in one breath
    n = mark(); phrase('Juno, go'); wait(lambda: len(users()) == u0 + 1, t=3, label='name + request sent')
    check(users()[-1] == 'go' and 'not used' not in wnote(), 'name and request in one breath: only the request is sent', users()[-1])
    wait(lambda: state()['mode'] == 'walking', t=4, label='walking after "Juno, go"'); reply(n, 'OK, going.')
    n = mark(); u0 = len(users()); phrase('Hey Juneau, what is ahead?'); wait(lambda: len(users()) == u0 + 1, t=3, label='greeting + other spelling sent')
    check(users()[-1] == 'what is ahead?', 'a greeting and another spelling of the name still count', users()[-1]); reply(n, 'The next four meters are clear.')
    # the name alone, then the request
    wait(lambda: pg.inner_text('#talkS') == 'or hold to talk', t=6, label='the heard line goes away'); check(True, 'and the line goes back after a moment')
    n = mark(); u0 = len(users()); s0 = sr()['starts']; phrase('Juno'); time.sleep(0.2)
    check(pg.locator('#talk.live').count() == 1 and pg.inner_text('#talkT') == 'Listening' and sr()['starts'] == s0, 'the name alone: listening for what comes next, on the same stream', sr())
    check([x for x in new_spoken(n) if x['text'] == 'Yes?' and x['rate'] == 1.15] != [], 'and Juno answers "Yes?"', new_spoken(n))
    hear('turn left', False); time.sleep(0.15); check(pg.inner_text('.u.live') == 'turn left', 'the words show while they are spoken', pg.inner_text('.u.live'))
    hear('turn left', True); wait(lambda: len(users()) == u0 + 1, t=4, label='sent after the pause'); check(users()[-1] == 'turn left' and pg.locator('#talk.live').count() == 0, 'then the request is sent', users()[-1])
    reply(n, 'Turning left.')
    n = mark(); u0 = len(users()); phrase('Hey Bruno'); time.sleep(0.2); hear('Yes', False); time.sleep(0.1); hear('Yes turn right', False); time.sleep(0.15)
    check(pg.inner_text('.u.live') == 'turn right', 'her own "Yes?", heard back by the microphone, is left out of the request', pg.inner_text('.u.live'))
    hear('Yes, turn right', True); wait(lambda: len(users()) == u0 + 1, t=4, label='sent without the echoed yes'); check(users()[-1] == 'turn right', 'and it is sent that way', users()[-1]); reply(n, 'Turning right.')
    # the name as recognizers often write it
    n = mark(); u0 = len(users()); phrase('Bruno, go'); wait(lambda: len(users()) == u0 + 1, t=3, label='"Bruno" counts as the name'); check(users()[-1] == 'go', '"Bruno, go" is heard as "Juno, go"', users()[-1]); reply(n, 'OK, going.')
    n = mark(); u0 = len(users()); phrase('Hey you know what is ahead'); wait(lambda: len(users()) == u0 + 1, t=3, label='"hey you know" counts as the name'); check(users()[-1] == 'what is ahead', 'after "hey", "you know" counts as the name too', users()[-1]); reply(n, 'The next four meters are clear.')
    # no waiting for the recognizer to finish a phrase: the words are used once they stop changing
    u0 = len(users()); t0 = time.time(); hear('Juno slower', False); wait(lambda: len(users()) == u0 + 1, t=3, label='a short request without a finished phrase'); dt = time.time() - t0
    check(users()[-1] == 'slower' and dt < 0.95, f'a whole short request is used after about half a second ({dt:.2f} s)', (users()[-1], dt)); n = mark(); hear('Juno slower', True); time.sleep(0.5)
    check(len(users()) == u0 + 1, 'its late ending is not sent again', users()[u0:]); quiet()
    u0 = len(users()); t0 = time.time(); hear('Juno what is that sound', False); wait(lambda: len(users()) == u0 + 1, t=3, label='a longer request without a finished phrase'); dt = time.time() - t0
    check(users()[-1] == 'what is that sound' and 0.9 < dt < 1.6, f'other requests wait about one second ({dt:.2f} s)', (users()[-1], dt)); hear('Juno what is that sound', True); time.sleep(0.4); quiet(1.0)
    phrase('Juno go'); wait(lambda: state()['mode'] == 'walking', t=4, label='walking before the stop tests'); quiet()
    u0 = len(users()); t0 = time.time(); hear('stop', False); wait(lambda: len(users()) == u0 + 1, t=2, label='stop while it is still being heard'); dt = time.time() - t0
    check(users()[-1] == 'stop' and dt < 0.7 and state()['mode'] == 'stopped', f'"stop" is acted on while the phrase is still open ({dt:.2f} s)', (users()[-1], dt))
    hear('stop', True); time.sleep(0.4); check(len(users()) == u0 + 1, 'and its ending is not a second stop', users()[u0:]); quiet(); time.sleep(2.8)
    u0 = len(users()); hear('stop saying that to me', False); time.sleep(0.6); hear('stop saying that to me', True); time.sleep(0.4); check(len(users()) == u0, '"stop saying that" is not a stop', users()[u0:])
    phrase('Juno go'); wait(lambda: state()['mode'] == 'walking', t=4, label='walking again for the next tests'); quiet()
    # stop needs no name
    n = mark(); u0 = len(users()); phrase('stop'); wait(lambda: len(users()) == u0 + 1, t=2, label='plain stop sent')
    check(users()[-1] == 'stop' and state()['mode'] == 'stopped', 'a plain "stop" needs no name', users()[-1])
    phrase('stop'); time.sleep(0.4); check(len(users()) == u0 + 1, 'the same stop heard again right after is not sent twice', users()[u0:]); reply(n, 'OK, stopped.')
    n = mark(); phrase('Juno go'); wait(lambda: state()['mode'] == 'walking', t=4, label='walking again')
    u0 = len(users()); phrase('stop stop stop'); wait(lambda: state()['mode'] == 'stopped', t=2, label='"stop stop stop" stops')
    check(users()[-1] == 'stop stop stop', 'a stop said three times is a stop', users()[-1]); reply(n, 'OK, stopped.'); time.sleep(2.4)
    # the page's own voice, heard back by the open microphone, is never a request
    pg.evaluate('window.__speechMs = 2500'); u0 = len(users()); tap('#status'); time.sleep(0.3)
    phrase('Juno go'); time.sleep(0.4); check(len(users()) == u0 and 'not used' in wnote(), 'a phrase that began while the page was talking is ignored', wnote())
    hear('stop', True); wait(lambda: len(users()) == u0 + 1, t=2, label='stop heard while the page talks'); check(users()[-1] == 'stop', 'but "stop" still cuts through', users()[-1])
    pg.evaluate('window.__speechMs = 250'); quiet(1.0)
    n = mark(); pg.locator('.j').first.tap(); time.sleep(0.2); check('Juno is ready. Tell me when you want to go.' in texts(n), 'Juno\'s opening line is read again when touched', texts(n)); time.sleep(1.8)
    u0 = len(users()); phrase('Juno is ready tell me when you want to go'); time.sleep(0.4)
    check(len(users()) == u0 and 'not used' in wnote(), "Juno's own sentence, heard a moment late, is not taken for a request", wnote())
    n = mark(); phrase('Juno, go'); wait(lambda: len(users()) == u0 + 1, t=3, label='a real request right after'); check(users()[-1] == 'go', 'and the user is still heard right after', users()[-1])
    wait(lambda: state()['mode'] == 'walking', t=4, label='walking'); reply(n, 'OK, going.')
    # the talk button still works, on the same stream
    tx, ty = center('#talk'); u0 = len(users()); s0 = sr()['starts']
    touch('touchStart', tx, ty); time.sleep(0.6); check(pg.locator('#talk.live').count() == 1 and sr()['starts'] == s0 and pg.inner_text('#talkS') == 'Let go to send', 'hold while the wake word is on: listening, and no second microphone stream', sr())
    n = mark(); hear('turn right', False); time.sleep(0.15); touch('touchEnd'); wait(lambda: len(users()) == u0 + 1, t=3, label='hold: sent after release')
    check(users()[-1] == 'turn right', 'hold: what was said is sent', users()[-1]); hear('turn right', True); time.sleep(0.5)
    check(len(users()) == u0 + 1 and pg.locator('#talk.live').count() == 0, 'the late ending of those words is not sent again', users()[u0:]); reply(n, 'Turning right.')
    phrase('Juno'); time.sleep(0.2); hear('keep going', False); time.sleep(0.15); u0 = len(users()); n = mark(); tap('#cStop'); wait(lambda: len(users()) == u0 + 1, t=3, label='stop sent')
    hear('keep going', True); time.sleep(0.5); check(users()[-1] == 'stop' and 'keep going' not in users() and pg.locator('#talk.live').count() == 0, 'Stop while listening: stops, and the half-said phrase is dropped for good', users()[-2:])
    reply(n, 'OK, stopped.')
    # the recognizer ends by itself (they all do): the page opens it again
    s0 = sr()['starts']; pg.evaluate("window.__sr.last.drop('no-speech')"); time.sleep(0.6)
    check(sr()['starts'] == s0 + 1 and 'listening' in wnote(), 'the stream is opened again when the recognizer stops by itself', sr())
    n = mark(); u0 = len(users()); phrase('Juno go'); wait(lambda: len(users()) == u0 + 1, t=3, label='heard on the new stream'); reply(n, 'OK, going.')
    # Chinese
    tap('#lang'); tap('#lang'); time.sleep(0.6); quiet(); x = sr()
    check(x['lang'] == 'zh-CN' and x['cont'] is True and pg.inner_text('#talkT') == '说“Hey Juno”' and pg.inner_text('#wakeW') == '唤醒词 开', 'language switch: the stream starts again in Chinese', (x, pg.inner_text('#talkT')))
    n = mark(); u0 = len(users()); phrase('朱诺，往左转'); wait(lambda: len(users()) == u0 + 1, t=3, label='Chinese name + request'); check(users()[-1] == '往左转', 'Chinese: name and request', users()[-1]); reply(n, '好，向左转。')
    n = mark(); u0 = len(users()); phrase('你好 Juno 前面有什么'); wait(lambda: len(users()) == u0 + 1, t=3, label='greeting + name in Latin letters'); check(users()[-1] == '前面有什么', 'Chinese greeting with the name in Latin letters', users()[-1]); reply(n, '前面四米内是空的。')
    u0 = len(users()); phrase('停停停'); wait(lambda: len(users()) == u0 + 1, t=2, label='Chinese stop'); check(users()[-1] == '停停停' and state()['intent'] == 'stop', 'Chinese "停" needs no name, also when repeated', users()[-1])
    tap('#lang'); tap('#lang'); time.sleep(0.6); quiet()
    # the setting survives a reload; the microphone opens with the first touch, and the page says so
    pg.reload(); wait(lambda: pg.locator('.j').count() >= 1, label='reloaded'); time.sleep(0.4)
    check(pg.text_content('#wakeW') == 'Wake word on' and sr()['starts'] == 0, 'the switch is remembered; nothing listens before the first touch', (pg.text_content('#wakeW'), sr()))
    pg.touchscreen.tap(195, 22); time.sleep(0.5); s = [x['text'] for x in new_spoken(0) if x['rate'] > 1]
    check(sr()['starts'] == 1 and any('The wake word is on: say Hey Juno' in x for x in s) and pg.inner_text('#talkT') == 'Say “Hey Juno”', 'first touch: the stream opens and the introduction mentions the wake word', (sr(), s))
    # switching it off closes the microphone; a refused microphone is said once and not retried
    quiet(); tap('#testBtn'); tap('#testBtn'); quiet(); tap('#wakeW'); tap('#wakeW'); time.sleep(0.5)
    check(pg.inner_text('#wakeW') == 'Wake word off' and pg.inner_text('#talkT') == 'Hold to talk' and wnote() == '', 'switching it off', pg.inner_text('#talkT'))
    s0 = sr(); time.sleep(1.3); check(sr()['starts'] == s0['starts'] and s0['aborts'] >= 1, 'closes the stream, and it stays closed', sr())
    u0 = len(users()); pg.evaluate("window.__sr.last._on = true"); hear('Juno go', True); time.sleep(0.3); check(len(users()) == u0, 'with the switch off nothing is listened to', users()[u0:])
    pg.evaluate('window.__sr.deny = true'); n = mark(); tap('#wakeW'); tap('#wakeW'); time.sleep(0.8); s1 = sr()['starts']; time.sleep(1.5)
    check(sr()['starts'] == s1 and 'The microphone is not allowed here' in texts(n) and pg.inner_text('#wakeW') == 'Wake word off' and pg.inner_text('#talkT') == 'Hold to talk', 'refused microphone: said once, switch back to off, no retry loop', (sr(), texts(n)))
    check(errs == [], 'no errors (wake word)', errs)
    ctx.close()

    # ---------------- iPhone on iOS 27: a spoken answer first, one short session, nothing cut, no wake word ----------------
    IOS27 = 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_7 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/27.1 Mobile/15E148 Safari/604.1'
    api('/api/reset', {})
    ctx, pg, errs, cdp = phone('window.__speechMs = 400;', ua=IOS27); spoken, new_spoken, texts, ui, mark, center, tap, touch, sr, hear = tools(pg, cdp)
    pg.goto(URL); wait(lambda: pg.locator('.j').count() >= 1, label='iPhone page ready'); time.sleep(0.4)
    pg.touchscreen.tap(195, 430); time.sleep(0.6); s = [x['text'] for x in new_spoken(0) if x['rate'] > 1]
    check(pg.inner_text('#talkT') == 'Tap to talk' and any('The big button is Talk: tap it, wait for Juno to answer, then speak.' in x for x in s), 'iPhone: the big button is tap only, and the introduction says so', (pg.inner_text('#talkT'), s))
    quiet(); tx, ty = center('#talk'); s0 = sr()['starts']; touch('touchStart', tx, ty); time.sleep(0.7); touch('touchEnd'); time.sleep(0.3)
    check(sr()['starts'] == s0 and pg.locator('#talk.live').count() == 0, 'iPhone: holding does not open the microphone', sr()); quiet()
    time.sleep(6.3); tap('#talk'); time.sleep(0.2); quiet()    # the hold read the button's name and armed it: let that pass, then a first tap that only reads the name
    check(sr()['starts'] == s0, 'iPhone: the first tap only reads the name', sr())
    n = mark(); u0 = len(users()); pg.evaluate('window.__sr.startMs = 500; window.__speechMs = 1100'); tap('#talk'); time.sleep(0.15)
    check(texts(n)[-1:] == ['Yes?'] and sr()['starts'] == s0 and pg.inner_text('#talkT') == 'One moment', 'iPhone: Juno answers first; the microphone is not open yet', (texts(n), sr(), pg.inner_text('#talkT')))
    wait(lambda: sr()['starts'] == s0 + 1, t=3, label='the session starts after the answer'); pg.evaluate('window.__speechMs = 400'); check(sr()['cont'] is False and pg.inner_text('#talkT') == 'One moment', 'then one short session is started; the button still says to wait', (sr(), pg.inner_text('#talkT')))
    wait(lambda: pg.inner_text('#talkT') == 'Listening', t=3, label='listening once the microphone is open')
    hear('what is', False); time.sleep(0.2); hear('what is ahead', False); wait(lambda: len(users()) == u0 + 1, t=3, label='sent once the words stop changing')
    check(users()[-1] == 'what is ahead' and sr()['stops'] == 0 and sr()['aborts'] == 0, 'iPhone: the words are sent and the session is not cut short', (users()[-1], sr()))
    hear('what is ahead', True); time.sleep(0.5); check(len(users()) == u0 + 1 and pg.locator('#talk.live').count() == 0, 'its own ending changes nothing', users()[u0:])
    wait(lambda: 'The next four meters are clear.' in texts(n), t=4, label='Juno answers'); quiet()
    n = mark(); u0 = len(users()); tap('#talk'); tap('#talk'); wait(lambda: pg.inner_text('#talkT') == 'Listening', t=4, label='second round listening')
    hear('go', False); time.sleep(0.15); tap('#talk'); wait(lambda: len(users()) == u0 + 1, t=2, label='a tap finishes at once')
    check(users()[-1] == 'go' and sr()['stops'] == 0 and sr()['aborts'] == 0, 'iPhone: a tap while listening sends what was heard, again without cutting', (users()[-1], sr())); wait(lambda: 'OK, going.' in texts(n), t=4, label='going'); quiet()
    n = mark(); u0 = len(users()); pg.evaluate('window.__sr.deaf = true'); tap('#talk'); tap('#talk'); wait(lambda: pg.inner_text('#talkT') == 'Listening', t=4, label='a session that hears nothing')
    hear('go', False); wait(lambda: any('The microphone gave me nothing' in x for x in texts(n)), t=11, label='a deaf session is given up and said')
    check(len(users()) == u0 and sr()['stops'] == 0 and sr()['aborts'] == 0 and pg.locator('#talk.live').count() == 0, 'iPhone: a session that hears nothing is given up after a while, uncut', sr()); pg.evaluate('window.__sr.deaf = false'); quiet()
    n = mark(); tap('#cStop'); wait(lambda: state()['mode'] == 'stopped', t=3, label='Stop button on the iPhone page'); quiet()
    tap('#testBtn'); tap('#testBtn'); quiet(); n = mark(); tap('#wakeW'); tap('#wakeW'); time.sleep(0.4)
    check(pg.inner_text('#wakeW') == 'Wake word off' and any('The wake word does not work in this iPhone browser yet' in x for x in ui(n)) and 'not on this iPhone yet' in pg.text_content('#wakeNote'), 'iPhone: the wake word switch stays off and says why', (ui(n), pg.text_content('#wakeNote')))
    check(errs == [], 'no errors (iPhone, iOS 27)', errs); ctx.close()
    ctx, pg, errs, cdp = phone(ua=IOS27.replace('Version/27.1', 'Version/26.2')); spoken, new_spoken, texts, ui, mark, center, tap, touch, sr, hear = tools(pg, cdp)
    pg.goto(URL); wait(lambda: pg.locator('.j').count() >= 1, label='older iPhone page ready'); time.sleep(0.3)
    check(pg.inner_text('#talkT') == 'Hold to talk' and pg.text_content('#wakeNote') == '', 'iPhone on iOS 26: unchanged (hold to talk, wake word offered)', pg.inner_text('#talkT')); ctx.close()

    # ---------------- the test log: what the page heard goes to the session log on the Pi ----------------
    if not PREVIEW:
        api('/api/reset', {})
        ctx, pg, errs, cdp = phone(); spoken, new_spoken, texts, ui, mark, center, tap, touch, sr, hear = tools(pg, cdp)
        pg.goto(URL + '?debug=1'); wait(lambda: pg.locator('.j').count() >= 1, label='debug page ready'); time.sleep(0.4)
        tap('#testBtn'); tap('#testBtn'); time.sleep(0.3); tap('#wakeW'); tap('#wakeW'); time.sleep(0.6)
        check('Test log on.' in pg.text_content('#wakeNote'), 'with ?debug=1 the test controls say the log is on', pg.text_content('#wakeNote'))
        hear('what a nice day', False); time.sleep(0.12); hear('what a nice day', True); time.sleep(0.2); hear('Bruno go', False); time.sleep(0.12); hear('Bruno go', True); time.sleep(1.6)
        log = [json.loads(l) for l in urllib.request.urlopen(B + '/api/log').read().decode().strip().split('\n')]; cl = [e for e in log if e['who'] == 'client']
        kinds = {e['what'] for e in cl}; heard_l = [(e['text'], e['used'], e['why']) for e in cl if e['what'] == 'heard']
        check({'hello', 'wake', 'sr', 'heard', 'say', 'tts'} <= kinds, 'the log has the page start, the stream, the recognizer events, what was heard, what was sent and what was spoken', sorted(kinds))
        check(heard_l == [('what a nice day', False, 'no name'), ('Bruno go', True, 'name')], 'each heard phrase is logged with whether it was used and why', heard_l)
        check(any(e['what'] == 'sr' and e.get('ev') == 'result' and e.get('text') == 'Bruno go' and e.get('fin') == 2 for e in cl) and any(e['what'] == 'hello' and 'Mozilla' in e.get('ua', '') and e.get('gentle') is False for e in cl), 'recognizer results and the browser are in it', [e for e in cl if e['what'] == 'hello'])
        check(errs == [], 'no errors (test log)', errs); ctx.close()
        ctx, pg, errs, cdp = phone(); pg.goto(URL); wait(lambda: pg.locator('.j').count() >= 1, label='plain page ready'); n0 = len(urllib.request.urlopen(B + '/api/log').read().decode().split('"client"'))
        pg.touchscreen.tap(195, 430); time.sleep(1.2); check(len(urllib.request.urlopen(B + '/api/log').read().decode().split('"client"')) == n0, 'without ?debug=1 the page reports nothing'); ctx.close()

    # ---------------- phone, touch: look ----------------
    PIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'shots', 'test_door.jpg')
    api('/api/reset', {})
    ctx, pg, errs, cdp = phone(); spoken, new_spoken, texts, ui, mark, center, tap, touch, sr, hear = tools(pg, cdp)
    pg.goto(URL); wait(lambda: pg.locator('.j').count() >= 1, label='look page ready'); time.sleep(0.4)
    m = pg.evaluate("[...document.querySelectorAll('.row2 .btn')].map(b => [b.id, b.scrollWidth <= b.clientWidth + 1 && b.scrollHeight <= b.clientHeight + 1])")
    check([i for i, ok in m] == ['cOver', 'cLook', 'cRep'] and all(ok for i, ok in m) and pg.inner_text('#cLook') == 'Look', 'a Look button sits between "I know, go on" and Repeat, nothing clipped', m)
    n = mark(); u0 = len(users()); tap('#cLook'); check((ui(n) or [''])[-1].startswith('Look. Juno takes a picture and says what is ahead.') and len(users()) == u0, 'Look, first tap: reads what it does', ui(n))
    n = mark(); tap('#cLook'); wait(lambda: len(users()) == u0 + 1, t=3, label='look sent'); check(users()[-1] == 'look', 'Look, second tap: asks Juno to look', users()[-1])
    wait(lambda: "I can't look. No camera is connected." in texts(n), t=4, label='no camera: Juno says so aloud')
    tap('#testBtn'); tap('#testBtn'); time.sleep(0.3)
    check(pg.inner_text('#camT') == 'Test picture off' and 'Camera: none' in pg.text_content('#camNote'), 'test controls: no camera, no test picture', pg.text_content('#camNote'))
    n = mark(); pg.set_input_files('#camFile', {'name': 'notes.txt', 'mimeType': 'text/plain', 'buffer': b'hello'}); wait(lambda: 'That file is not a picture I can use' in texts(n), t=4, label='a file that is not a picture is refused aloud')
    check(pg.inner_text('#camT') == 'Test picture off', 'and nothing is set')
    n = mark(); pg.set_input_files('#camFile', PIC); wait(lambda: pg.inner_text('#camT') == 'Test picture on', t=5, label='test picture accepted')
    wait(lambda: 'Test picture set. Press Look to hear it described.' in texts(n), t=3, label='the page says the picture is in'); check('Camera: test picture' in pg.text_content('#camNote') and state()['camera'] == 'test picture', 'the note and the state show the test picture', pg.text_content('#camNote'))
    time.sleep(0.5); n = mark(); tap('#camT'); check((ui(n) or [''])[-1].startswith('Test picture, on'), 'the switch reads its state', ui(n))
    tap('#testBtn'); tap('#testBtn'); time.sleep(0.3)
    n = mark(); u0 = len(users()); tap('#cLook'); tap('#cLook'); wait(lambda: pg.locator('.pic img').count() == 1, t=5, label='the picture appears in the conversation')
    want = 'I took a picture, but I need my language model to describe it.' if PREVIEW else 'I can see a picture of '
    wait(lambda: any(t.startswith(want) for t in texts(n)), t=5, label='Juno speaks about the picture')
    time.sleep(0.4); im = pg.evaluate("(() => { const i = document.querySelector('.pic img'), r = i.getBoundingClientRect(); return {ok: i.complete && i.naturalWidth > 0, w: Math.round(r.width), h: Math.round(r.height), alt: i.alt}; })()")
    check(im['ok'] and 20 < im['h'] <= 133 and im['w'] <= 221 and im['alt'] == 'A picture Juno took', 'the picture is shown small, with a text alternative', im)
    n = mark(); pg.locator('.pic').tap(); time.sleep(0.3); check(ui(n) == ['A picture Juno took'], 'touching the picture says what it is', ui(n))
    over = pg.evaluate("[document.documentElement.scrollWidth, window.innerWidth, document.documentElement.scrollHeight, window.innerHeight]"); check(over[0] <= over[1] and over[2] <= over[3], 'the page still fits the screen', over)
    tap('#testBtn'); tap('#testBtn'); tap('#camT'); tap('#camT'); wait(lambda: pg.inner_text('#camT') == 'Test picture off', t=3, label='test picture removed'); check(state()['camera'] == 'none', 'removing it leaves no camera')
    tap('#lang'); tap('#lang'); time.sleep(0.3); check(pg.inner_text('#cLook') == '看一下' and pg.inner_text('#camT') == '测试照片 关', 'Chinese labels', (pg.inner_text('#cLook'), pg.inner_text('#camT')))
    n = mark(); tap('#cLook'); tap('#cLook'); wait(lambda: '我看不了，没有接摄像头。' in texts(n), t=4, label='Chinese page: the answer is Chinese'); check(users()[-1] == '看一下', 'and the request is shown in Chinese', users()[-1])
    check(errs == [], 'no errors (look)', errs)
    ctx.close()

    # ---------------- a browser with no voice input ----------------
    ctx, pg, errs, cdp = phone('window.__noSR = true;'); spoken, new_spoken, texts, ui, mark, center, tap, touch, sr, hear = tools(pg, cdp)
    pg.goto(URL); wait(lambda: pg.locator('.j').count() >= 1, label='no-voice page ready'); time.sleep(0.3)
    check(pg.inner_text('#talkT') == 'No voice input here' and pg.locator('#talk.off').count() == 1, 'no voice input: the big button says so', pg.inner_text('#talkT'))
    tap('#talk'); tap('#talk'); time.sleep(0.2); check(all(t == 'Voice input is not available here. Use the buttons above.' for t in ui()) and len(ui()) >= 1, 'and reads why when touched', ui())
    u0 = len(users()); tap('#testBtn'); tap('#testBtn'); pg.fill('#txt', 'go'); tap('#send'); tap('#send'); wait(lambda: len(users()) == u0 + 1, t=3, label='typing in the test controls still works')
    check(errs == [], 'no errors (no voice input)', errs); ctx.close()

    # ---------------- computer, mouse ----------------
    api('/api/reset', {})
    ctx = b.new_context(viewport={'width': 900, 'height': 800}, locale='en-US'); ctx.add_init_script(STUB); pg = ctx.new_page(); PG[0] = pg; errs = []
    pg.on('console', lambda m: errs.append(m.text) if m.type == 'error' else None); pg.on('pageerror', lambda e: errs.append(str(e)))
    texts = lambda: [s['text'] for s in pg.evaluate('window.__spoken') if 'text' in s and s['text'].strip()]
    pg.goto(URL); wait(lambda: pg.locator('.j').count() >= 1, label='desktop page ready'); time.sleep(0.3)
    u0 = len(users()); pg.click('#cGo'); time.sleep(0.2)
    check(texts() == ['Go. Tap again to use it'] and len(users()) == u0, 'mouse: first click reads', texts())
    pg.click('#cGo'); wait(lambda: len(users()) == u0 + 1, t=3, label='mouse: second click acts')
    pg.focus('#cStop'); u0 = len(users()); pg.keyboard.press('Enter'); wait(lambda: len(users()) == u0 + 1, t=3, label='keyboard Enter acts at once')
    # mouse: press and hold the talk button
    r = pg.locator('#talk').bounding_box(); u0 = len(users()); s0 = pg.evaluate('window.__sr.starts')
    pg.mouse.move(r['x'] + r['width']/2, r['y'] + r['height']/2); pg.mouse.down(); time.sleep(0.6)
    check(pg.evaluate('window.__sr.starts') == s0 + 1 and pg.locator('#talk.live').count() == 1, 'mouse: holding the talk button listens')
    pg.evaluate("window.__sr.last.hear('turn left', false)"); pg.mouse.up(); wait(lambda: len(users()) == u0 + 1, t=3, label='mouse: sent on release')
    time.sleep(0.6); check(users()[-1] == 'turn left' and pg.evaluate('window.__sr.starts') == s0 + 1, 'mouse: sent once, no second session from the click', users()[-1])
    check(errs == [], 'no errors in the page (desktop)', errs)
    ctx.close(); b.close()

print('\n' + ('ALL OK' if not fails else f'{len(fails)} FAILED: ' + '; '.join(fails)))
sys.exit(1 if fails else 0)
