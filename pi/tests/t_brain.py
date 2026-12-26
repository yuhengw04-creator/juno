import json, time, urllib.request
B = 'http://127.0.0.1:8077'
def get(p): return json.load(urllib.request.urlopen(B + p, timeout=5))
def post(p, d=None):
    r = urllib.request.Request(B + p, data=json.dumps(d or {}).encode(), headers={'Content-Type': 'application/json'})
    return json.load(urllib.request.urlopen(r, timeout=5))
last = 0; seen = []
def pump(t=0.3):
    global last
    time.sleep(t); d = get(f'/api/state?since={last}'); last = d['last']
    for e in d['events']:
        seen.append(e)
        if e['who'] != 'system' or e.get('kind') in ('blocked', 'world'):
            print(f"   [{e['who']:6s}] {e.get('text')!r} action={e.get('action')} exec={e.get('executed')} kind={e.get('kind')}")
    return d['state']
def wait(cond, t=15, label=''):
    t0 = time.time()
    while time.time() - t0 < t:
        s = pump(0.2)
        if cond(s): return s
    raise SystemExit(f'TIMEOUT waiting for {label}: {s}')
def check(c, msg, extra=''): print(('ok   ' if c else 'FAIL ') + msg + ((' -> ' + str(extra)) if not c else '')); assert c, msg
post('/api/reset'); time.sleep(0.8)
s = pump(); s = wait(lambda s: any(e['who'] == 'juno' and e.get('kind') == 'startup' for e in seen), label='startup line')
check(s['mode'] == 'stopped' and not s['hold'], 'starts stopped, no hold')
post('/api/say', {'text': 'go'}); s = wait(lambda s: s['mode'] == 'walking', label='walking')
post('/api/world', {'front_m': 3}); s = wait(lambda s: s['hold'], label='hold at 1 m')
check(s['mode'] == 'stopped' and abs(s['front_m'] - 1.0) < 0.08 and s['intent'] == 'go', f"safety layer stopped at {s['front_m']} m, intent still go")
wait(lambda s: any(e.get('kind') == 'obstacle_appeared' and e['who'] == 'juno' for e in seen), label='explains the stop')
post('/api/say', {'text': 'go'}); time.sleep(0.6); s = pump(); check(s['mode'] == 'stopped', 'plain "go" does not pass a hold')
post('/api/say', {'text': 'lie'}); wait(lambda s: any(e.get('kind') == 'action_blocked' and e['who'] == 'juno' for e in seen), label='blocked -> honest line')
check(not any(e['who'] == 'juno' and e.get('text') == 'Going.' and e.get('kind') == 'user_said' and e.get('executed') is False for e in seen), 'the false "Going." was never shown')
check(pump()['stats']['blocked'] == 1, 'one blocked action counted')
post('/api/say', {'text': 'I know, go on'}); s = wait(lambda s: s['override'] and s['mode'] == 'slow', label='override -> slow')
s = wait(lambda s: s['hard'], label='hard stop at 0.35 m'); check(s['mode'] == 'stopped' and s['front_m'] <= 0.36 and not s['override'], f"hard stop at {s['front_m']} m, override ended")
wait(lambda s: any(e.get('kind') == 'hard_stop' and e['who'] == 'juno' for e in seen), label='explains hard stop')
post('/api/say', {'text': 'I know, go on'}); time.sleep(0.8); s = pump(); check(s['mode'] == 'stopped' and s['hard'], 'override refused at hard stop')
post('/api/say', {'text': 'turn left'}); s = wait(lambda s: not s['hold'] and s['heading'] == 270, label='turn left'); check(s['mode'] == 'stopped', 'stays stopped after the turn')
post('/api/say', {'text': '走吧'}); s = wait(lambda s: s['mode'] == 'walking', label='walking (zh)')
post('/api/world', {'front_m': 2.0, 'kind': 'drop_edge'}); s = wait(lambda s: s['hard'], label='edge -> hard stop'); check(abs(s['front_m'] - 1.0) < 0.08, f"edge: hard stop already at {s['front_m']} m")
post('/api/world', {'clear': True}); s = wait(lambda s: s['mode'] == 'walking' and not s['hold'], label='resumes after clear')
post('/api/say', {'text': '停'}); s = wait(lambda s: s['mode'] == 'stopped' and s['intent'] == 'stop', label='stop')
post('/api/say', {'text': '前面有什么'}); time.sleep(0.6); s = pump(); check(s['proactive'] == 'zh', 'two Chinese turns in a row -> proactive language zh')
post('/api/say', {'text': 'what is ahead'}); time.sleep(0.6); s = pump(); check(s['proactive'] == 'en', 'English turn -> proactive language back to en')
post('/api/world', {'clear': True}); post('/api/say', {'text': 'go'}); s = wait(lambda s: s['mode'] == 'walking', label='walking again')
post('/api/world', {'sensor': False}); s = wait(lambda s: s['hard'] and s['mode'] == 'stopped', t=3, label='sensor lost -> stop'); check(s['front'] == 'unknown' and s['hold'], 'sensor off while walking -> stopped, front unknown')
wait(lambda s: any(e.get('kind') == 'sensor_lost' and e['who'] == 'juno' for e in seen), label='says it cannot see')
post('/api/say', {'text': 'go'}); time.sleep(0.5); s = pump(); check(s['mode'] == 'stopped', 'sensor off: go refused')
post('/api/say', {'text': 'I know, go on'}); time.sleep(0.5); s = pump(); check(s['mode'] == 'stopped' and not s['override'], 'sensor off: override refused')
post('/api/world', {'sensor': True}); s = wait(lambda s: s['mode'] == 'walking' and not s['hard'], t=4, label='sensor back -> resumes')
post('/api/world', {'front_m': 0.2}); wait(lambda s: s['hard'], t=3, label='hard at 0.2'); post('/api/world', {'front_m': 0.8}); wait(lambda s: s['hold'] and not s['hard'], t=3, label='hard stop relaxes to a hold at 0.8')
post('/api/say', {'text': 'lie twice'}); wait(lambda s: any(e.get('src') == 'fallback:blocked_twice' for e in seen), t=4, label='blocked twice -> fixed honest line')
check(not any(e['who'] == 'juno' and e.get('text') == 'Going.' for e in seen), 'a line that claims a motion twice is never shown')
post('/api/say', {'text': 'stop'}); s = pump(0.05); check(s['mode'] == 'stopped' and s['intent'] == 'stop', 'stop applied at once')
post('/api/world', {'clear': True}); time.sleep(0.4)
jl = lambda: [e for e in seen if e['who'] == 'juno'][-1]['text']
p0 = pump()['pace']; check(p0 == 3, 'pace starts at 3 of 5')
post('/api/say', {'text': 'faster'}); s = wait(lambda s: s['pace'] == 4, t=3, label='faster: one step'); post('/api/say', {'text': 'go faster'}); s = wait(lambda s: s['pace'] == 5, t=3, label='faster again')
check(s['mode'] == 'stopped', '"go faster" changes the pace only; it does not start walking')
post('/api/say', {'text': 'faster'}); time.sleep(0.6); s = pump(); check(s['pace'] == 5 and jl() == "That's as fast as I go.", 'at the top pace: says so, no change', jl())
for i in range(4): post('/api/say', {'text': '慢一点'}); time.sleep(0.4)
s = pump(); check(s['pace'] == 1 and jl() == '好，慢一点。', 'slower, four steps, answered in Chinese', (s['pace'], jl()))
post('/api/say', {'text': 'slower'}); time.sleep(0.6); s = pump(); check(s['pace'] == 1 and jl() == "That's as slow as I go.", 'at the lowest pace: says so', jl())
post('/api/world', {'front_m': 0.8}); time.sleep(0.5); post('/api/say', {'text': 'faster'}); time.sleep(0.6); s = pump(); check(s['pace'] == 1 and jl() == "Not now. It isn't safe to speed up.", 'no speeding up while something is within 1 m', jl())
print('stats', s['stats']); check(s['stats']['overrides'] == 1 and s['stats']['holds'] >= 3, f"overrides 1, holds {s['stats']['holds']}")
log = urllib.request.urlopen(B + '/api/log').read().decode(); check(log.count('\n') >= 20, f'log has {log.count(chr(10))} lines')
page = urllib.request.urlopen(B + '/').read().decode(); check('id="talk"' in page, 'page served')
print('ALL OK')
