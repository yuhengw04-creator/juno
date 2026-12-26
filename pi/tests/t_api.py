"""The kept-open connection to the API (v0.5.1), against a local stand-in for api.anthropic.com (plain HTTP, port 8099)."""
import http.client, json, os, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
os.environ.pop('JUNO_FAKE_LLM', None)
for k in ('HTTPS_PROXY', 'https_proxy'): os.environ.pop(k, None)
S = {'conns': 0, 'reqs': [], 'mode': 'ok'}
REPLY = {'content': [{'type': 'tool_use', 'input': {'say': 'hi', 'lang': 'en', 'action': 'none', 'override': False, 'note': 'x'}}], 'usage': {'input_tokens': 9, 'output_tokens': 3, 'cache_read_input_tokens': 5}}
class Fake(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    def setup(self): S['conns'] += 1; super().setup()
    def log_message(self, *a): pass
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['Content-Length']))); S['reqs'].append({'path': self.path, 'key': self.headers.get('x-api-key'), 'body': body}); mode = S['mode']
        if mode == 'slow': time.sleep(2.5)
        code, out = (529, {'type': 'error', 'error': {'type': 'overloaded_error'}}) if mode == 'overloaded' else (500, None) if mode == 'broken' else (200, REPLY)
        b = json.dumps(out).encode() if out is not None else b'<html>oops</html>'
        self.send_response(code); self.send_header('Content-Type', 'application/json'); self.send_header('Content-Length', str(len(b)))
        if mode == 'says_close': self.send_header('Connection', 'close')
        self.end_headers(); self.wfile.write(b); self.wfile.flush()
        if mode in ('drop_after', 'says_close'): self.close_connection = True        # drop_after: the far end closes an idle connection without saying so
srv = ThreadingHTTPServer(('127.0.0.1', 8099), Fake); srv.daemon_threads = True; threading.Thread(target=srv.serve_forever, daemon=True).start()
import brain
brain.FAKE = False; brain.PROXY = False; brain.API_TIMEOUT = 1
brain.http.client.HTTPSConnection = lambda host, timeout=None: http.client.HTTPConnection('127.0.0.1', 8099, timeout=timeout)
kf = tempfile.NamedTemporaryFile('w', suffix='.key', delete=False); kf.write('test-key-not-real\n'); kf.close(); brain.KEY_FILE = kf.name
fails = []
def check(c, msg, extra=''):
    print(('ok   ' if c else 'FAIL ') + msg + (('   -> ' + str(extra)) if (extra != '' and not c) else ''))
    if not c: fails.append(msg)
msgs = [{'role': 'user', 'content': '<state>\nmoving: stopped\n</state>\n<event>startup</event>'}]
out, usage = brain.ask_model(msgs); r = S['reqs'][-1]
check(out['say'] == 'hi' and usage['cache_read_input_tokens'] == 5, 'a reply and its usage come back', (out, usage))
check(r['path'] == '/v1/messages' and r['key'] == 'test-key-not-real' and r['body']['model'] == brain.MODEL and r['body']['tool_choice'] == {'type': 'tool', 'name': 'juno_reply'}, 'the request is the one the API expects', r['path'])
sysb = r['body']['system']; check(isinstance(sysb, list) and len(sysb) == 1 and sysb[0]['cache_control'] == {'type': 'ephemeral'} and sysb[0]['text'].startswith('# Juno role card') and len(sysb[0]['text']) > 3000, 'the role card is sent as one block marked to be kept ready', str(sysb)[:120])
brain.ask_model(msgs); brain.ask_model(msgs); check(S['conns'] == 1 and len(S['reqs']) == 3, 'three turns use one connection', S['conns'])
S['mode'] = 'drop_after'; brain.ask_model(msgs); S['mode'] = 'ok'; time.sleep(0.2); c0 = S['conns']
out, _ = brain.ask_model(msgs); check(out['say'] == 'hi' and S['conns'] == c0 + 1, 'a connection the far end closed is opened again without the turn failing', (S['conns'], c0))
S['mode'] = 'says_close'; brain.ask_model(msgs); S['mode'] = 'ok'; c0 = S['conns']; brain.ask_model(msgs); check(S['conns'] == c0 + 1 and brain.API.conn is not None, 'a reply that says "close" is respected', S['conns'])
S['mode'] = 'overloaded'
try: brain.ask_model(msgs); check(False, 'overloaded should raise')
except RuntimeError as e: check(str(e) == 'api_529_overloaded_error', 'an API error is named', str(e))
S['mode'] = 'broken'
try: brain.ask_model(msgs); check(False, 'broken should raise')
except RuntimeError as e: check(str(e) == 'api_500', 'an error page without JSON is named by its status', str(e))
S['mode'] = 'ok'; out, _ = brain.ask_model(msgs); check(out['say'] == 'hi', 'the next turn works again')
S['mode'] = 'slow'; t0 = time.time(); n0 = len(S['reqs'])
try: brain.ask_model(msgs); check(False, 'slow should time out')
except Exception as e: dt = time.time() - t0; check(isinstance(e, (TimeoutError, OSError)) and 0.9 < dt < 1.6, f'a reply that takes too long gives up after the time limit, once ({dt:.1f} s)', (type(e).__name__, dt))
time.sleep(1.8); check(len(S['reqs']) == n0 + 1 and brain.API.conn is None, 'and the question is not asked twice', len(S['reqs']) - n0)
S['mode'] = 'ok'; c0 = S['conns']; ok = brain.API.warm(); time.sleep(0.1); check(ok and S['conns'] == c0 + 1 and len(S['reqs']) == n0 + 1, 'warm: the connection is opened ahead, nothing is sent', (ok, S['conns'] - c0))
brain.ask_model(msgs); check(S['conns'] == c0 + 1, 'and the next turn uses it', S['conns'] - c0)
brain.API.used -= 100; c0 = S['conns']; brain.ask_model(msgs); check(S['conns'] == c0 + 1, 'a connection left idle for long is not trusted: a new one is opened', S['conns'] - c0)
out, _ = brain.ask_model(msgs + [{'role': 'assistant', 'content': 'x'}, {'role': 'user', 'content': [{'type': 'image', 'source': {'type': 'base64', 'media_type': 'image/jpeg', 'data': 'AAAA'}}, {'type': 'text', 'text': 'camera_frame'}]}], picture=True)
check(S['reqs'][-1]['body']['max_tokens'] == 400 and out['say'] == 'hi', 'a turn with a picture goes the same way')
import socket as _s
real, state = brain.http.client.HTTPSConnection, {'n': 0}
def flaky(host, timeout=None):
    state['n'] += 1
    if state['n'] <= state['fail']: raise _s.gaierror(-3, 'Temporary failure in name resolution')
    return real(host, timeout=timeout)
brain.http.client.HTTPSConnection = flaky; brain.API.close(); state.update(n=0, fail=1); out, _ = brain.ask_model(msgs)
check(out['say'] == 'hi' and state['n'] == 2, 'the API address cannot be looked up once: the turn tries again and works', state)
brain.API.close(); state.update(n=0, fail=2)
try: brain.ask_model(msgs); check(False, 'two failed lookups should raise')
except OSError as e: check(state['n'] == 2, 'it cannot be looked up twice: the turn gives up (and a fixed line is said)', state)
brain.http.client.HTTPSConnection = real
J = brain.Juno(); ev = J.turn('startup'); check(ev['text'] == 'hi' and ev['src'] == 'model' and ev['tokens'] == [9, 3, 5], 'a whole turn through the kept-open connection; the log shows how much came from the cache', ev.get('tokens'))
os.unlink(kf.name); print('\n' + ('ALL OK' if not fails else f'{len(fails)} FAILED: ' + '; '.join(fails))); sys.exit(1 if fails else 0)
