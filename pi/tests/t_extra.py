import json, time, urllib.request
def mk(B):
    def get(p): return json.load(urllib.request.urlopen(B + p, timeout=5))
    def post(p, d=None):
        r = urllib.request.Request(B + p, data=json.dumps(d or {}).encode(), headers={'Content-Type': 'application/json'}); return json.load(urllib.request.urlopen(r, timeout=5))
    return get, post
def check(c, msg, extra=''): print(('ok   ' if c else 'FAIL ') + msg + ((' -> ' + str(extra)) if not c else '')); assert c, msg
# (a) the model takes 1 s to answer: Stop must not wait for it
get, post = mk('http://127.0.0.1:8078'); post('/api/reset'); get('/api/state?since=0'); time.sleep(1.4); base = get('/api/state?since=0')['last']   # the first poll after a reset starts the opening line; only what comes after it counts
post('/api/say', {'text': 'go'}); time.sleep(0.3); check(get('/api/state?since=0')['state']['mode'] == 'stopped', '"go" waits for the model (slow model: not walking after 0.3 s)')
time.sleep(1.2); check(get('/api/state?since=0')['state']['mode'] == 'walking', 'walking once the model has answered')
t0 = time.time(); post('/api/say', {'text': 'Stop!'}); d = get(f'/api/state?since={base}'); dt = time.time() - t0
check(d['state']['mode'] == 'stopped' and d['state']['intent'] == 'stop', f'Stop is applied before the model answers ({dt*1000:.0f} ms after the request)')
check(not any(e['who'] == 'juno' and e.get('kind') == 'user_said' and 'stopped' in e.get('text', '').lower() for e in d['events']), 'at that moment Juno has not even spoken yet')
time.sleep(1.3); check(any(e['who'] == 'juno' and e.get('text') == 'OK, stopped.' for e in get(f'/api/state?since={base}')['events']), 'the spoken confirmation follows')
post('/api/say', {'text': '等一下'}); check(get('/api/state?since=0')['state']['intent'] == 'stop', 'Chinese stop words work the same way')
def until(mode, t=6):                                   # the slow model answers one turn per second, in order
    t0 = time.time()
    while time.time() - t0 < t:
        if get('/api/state?since=999999')['state']['mode'] == mode: return True
        time.sleep(0.1)
    return False
mode = lambda: get('/api/state?since=999999')['state']['mode']
post('/api/say', {'text': 'go'}); check(until('walking'), 'walking again')
post('/api/say', {'text': 'Stop, stop, stop!'}); check(mode() == 'stopped', 'a repeated stop is also applied before the model answers')
time.sleep(1.4); post('/api/say', {'text': 'go'}); check(until('walking'), 'walking once more')
post('/api/say', {'text': "don't stop"}); check(mode() == 'walking', '"don\'t stop" is not taken for a stop by the program (the model decides what it means)')
time.sleep(1.6); post('/api/say', {'text': 'go'}); check(until('walking'), 'walking a third time')
post('/api/say', {'text': 'please stop here'}); check(mode() == 'stopped', '"please stop here" is a plain stop')
# (b) no API key / no network: the fixed lines take over, stop and go still work
get, post = mk('http://127.0.0.1:8079'); b0 = get('/api/state?since=0')['last']; post('/api/reset'); get('/api/state?since=0'); time.sleep(0.8)
ev = get(f'/api/state?since={b0}')['events']; j = [e for e in ev if e['who'] == 'juno']
check(j and j[-1]['text'].startswith('Juno is ready') and j[-1]['src'].startswith('fallback:no_api_key'), 'no key: opening line from the fixed lines, marked as fallback', j[-1:] )
post('/api/say', {'text': 'go'}); time.sleep(0.6); d = get('/api/state?since=0'); check(d['state']['mode'] == 'walking', 'no key: "go" still works')
post('/api/world', {'front_m': 1.3}); time.sleep(1.6); d = get('/api/state?since=0'); check(d['state']['hold'] and d['state']['mode'] == 'stopped', 'no key: safety layer still stops')
check([e for e in d['events'] if e['who'] == 'juno'][-1]['text'] == 'Stopping. Something is 1 meter ahead.', 'no key: still explains the stop')
check(d['state']['stats']['fallbacks'] >= 3, 'fallbacks are counted')
# (c) v0.5.1: a reset while the model is still thinking: the old answer is dropped, and nothing waiting is answered in the new session
get, post = mk('http://127.0.0.1:8078'); post('/api/reset'); get('/api/state?since=0'); time.sleep(1.5)
post('/api/say', {'text': 'go'}); post('/api/say', {'text': 'faster'}); time.sleep(0.3); post('/api/reset'); base = get('/api/state?since=999999')['last']
time.sleep(0.2); get('/api/state?since=0'); time.sleep(3.2); d = get(f'/api/state?since={base - 1}')
juno = [e for e in d['events'] if e['who'] == 'juno']
check(len(juno) == 1 and juno[0]['kind'] == 'startup', 'reset during a slow turn: only the new opening line is said', [(e.get('kind'), e.get('text')) for e in juno])
check(d['state']['mode'] == 'stopped' and d['state']['pace'] == 3 and d['state']['stats']['turns'] == 1, 'and the old "go" and "faster" did nothing to the new session', d['state'])
# (d) v0.5.1: the page's test log goes to the log file only; the early connection call answers at once
get, post = mk('http://127.0.0.1:8077'); post('/api/reset'); get('/api/state?since=0'); time.sleep(0.4); base = get('/api/state?since=0')['last']
r = post('/api/client', {'items': [{'what': 'heard', 'ms': 1234, 'text': 'Bruno go', 'used': True, 'why': 'name'}, {'what': 'sr', 'ev': 'start', 'id': 7, 'who': 'juno', 't': 1, 'deep': {'x': 1}}, 'junk', {'what': 'x'*500}]})
check(r == {'ok': True, 'n': 3}, 'test log lines are accepted', r)
log = urllib.request.urlopen('http://127.0.0.1:8077/api/log').read().decode().strip().split('\n'); recs = [json.loads(l) for l in log if '"client"' in l]
check(len(recs) == 3 and recs[0]['text'] == 'Bruno go' and recs[0]['used'] is True and recs[0]['who'] == 'client', 'they are in the session log', recs[:1])
check(recs[1]['who'] == 'client' and 'deep' not in recs[1] and 'id' not in recs[1] and len(recs[2]['what']) == 240, 'a line cannot pose as an event, nest data, or be long', recs[1:])
check(get('/api/state?since=0')['last'] == base and not any(e['who'] == 'client' for e in get('/api/state?since=0')['events']), 'they do not enter the conversation')
check(get('/api/state?since=0')['state']['debug'] is False, 'the test log is off unless the Pi was started with it')
t0 = time.time(); r = post('/api/warm'); check(r == {'ok': True} and time.time() - t0 < 0.5, 'the early connection call answers at once', r)
print('ALL OK')
