#!/usr/bin/env python3
"""Juno brain v0.8: phone page + persona (Claude API) + safety layer + a body (simulated, or the real one with JUNO_BODY=real) + a camera + ears and a voice (ears.py).
Default is still a DRY RUN. With JUNO_BODY=real it talks to the wheels and servos through body.py, and only after the control page is armed.
  /           the voice page (for the user)
  /control    the control page (for the handler / demo): joystick, motions, stop, Juno's replies
  python3 brain.py            serve http://<pi>:8000  (and https on 8443 if cert.pem / key.pem exist next to this file)
  python3 brain.py --camera-test    take one picture, say which program took it, save it to logs/camera-test.jpg
Files next to it: persona.md (the role card), .anthropic_key (your API key, private), web/index.html, logs/."""
import base64, http.client, json, os, queue, re, shlex, shutil, socket, ssl, subprocess, sys, tempfile, threading, time, urllib.error, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
KEY_FILE = os.path.join(HERE, '.anthropic_key')
PERSONA_FILE = os.path.join(HERE, 'persona.md')
WEB_DIR = os.path.join(HERE, 'web')
LOG_DIR = os.path.join(HERE, 'logs')
MODEL = os.environ.get('JUNO_MODEL', 'claude-haiku-5-5')
PORT = int(os.environ.get('JUNO_PORT', '8000'))
FAKE = os.environ.get('JUNO_FAKE_LLM') == '1'       # tests: no network, fixed lines
FAKE_DELAY = float(os.environ.get('JUNO_FAKE_DELAY', '0'))   # tests: pretend the model takes this long
DEBUG = os.environ.get('JUNO_DEBUG') == '1'          # test rounds: the phone page also reports what its microphone heard (see /api/client)
EARS_WHY = 'not started'                             # why the Pi has no ears, when it has none
try:                                                 # the Pi's own ears and voice: optional, see ears.py
    import ears as ears_mod
except Exception as _e:                              # the file is missing or cannot load: the page uses the phone's own speech recognition
    ears_mod, EARS_WHY = None, 'ears.py: ' + type(_e).__name__
EARS = None                                          # set in main()
BODY = None                                          # body.Body() with JUNO_BODY=real, set in main()
BODY_WHY = 'simulated (JUNO_BODY not set)'
LIDAR = None                                         # lidar.Lidar() when the real body has the RPLIDAR plugged in
LIDAR_WHY = 'needs the real body'
EXPLORE = None                                       # explore.Explorer(): drive around by itself and map (needs the lidar)
TRUST_FRONT = os.environ.get('JUNO_TRUST_FRONT') == '1'    # real body without a lidar: let Juno go forward anyway (the handler watches)
PACE_PCT = [int(x) for x in os.environ.get('JUNO_PACE_PCT', '25,32,40,50,60').split(',')]   # wheel power for pace 1..5 (Mega -100..100)
SLOW_PCT = int(os.environ.get('JUNO_SLOW_PCT', '18'))
TURN_PCT, TURN_S = int(os.environ.get('JUNO_TURN_PCT', '40')), float(os.environ.get('JUNO_TURN_S', '1.2'))   # a left/right turn: this power for this long
MOTIONS = ('greet', 'refuse')                         # actions the model may ask for that are body motions
MOTION_FILE = {'greet': 'greeting', 'refuse': 'refuse'}

HOLD_M, HARD_M, CLEAR_M = 1.0, 0.35, 4.0             # safety hold / cannot be overridden / "clear" beyond this
PACES, V_SLOW = [0.18, 0.24, 0.30, 0.38, 0.46], 0.12    # simulated walking speeds for pace 1..5, and the slow pass speed, m/s
PACE_START = 3
MAX_PER_MIN, MAX_PER_DAY = 30, 3000                  # API call limits (protect the credits)
API_TIMEOUT = 10
CAMERA_CMD = os.environ.get('JUNO_CAMERA_CMD', '')    # a command that writes one JPEG to stdout. Empty: find the Pi camera by itself
FRAME_W, FRAME_H = 1024, 768                          # size of the picture sent to the model (about 1,000 tokens)
FRAME_MAX = 5_000_000                                 # largest picture accepted, in bytes
SAVE_FRAMES = os.environ.get('JUNO_SAVE_FRAMES') == '1'   # also keep the pictures in logs/frames/. Off by default: they show people and places
CAM_LOCK = threading.Lock()                           # one program at a time talks to the camera
CAM_LAST = {'b': None, 't': 0.0, 'busy': False, 'why': ''}   # the latest picture, for the camera card on the control page

TOOL = {
    'name': 'juno_reply',
    'description': "Juno's reply for this turn: what to say aloud and which action to request from the program.",
    'input_schema': {
        'type': 'object',
        'properties': {
            'say': {'type': 'string', 'description': 'What Juno says aloud now. Empty string when Juno should stay silent.'},
            'lang': {'type': 'string', 'enum': ['en', 'zh'], 'description': 'Language of say.'},
            'action': {'type': 'string', 'enum': ['none', 'go', 'slow', 'stop', 'left', 'right', 'faster', 'slower', 'look', 'greet', 'refuse']},
            'override': {'type': 'boolean', 'description': 'true only if the user has just explicitly told Juno to go on despite its warning.'},
            'note': {'type': 'string', 'description': 'Why, in six words or fewer, for the log. Never spoken.'},
        },
        'required': ['say', 'lang', 'action', 'override', 'note'],
    },
}

START = {'en': 'Juno is ready. Tell me when you want to go.', 'zh': 'Juno 准备好了。你说走，我们就出发。'}
BLOCKED = {'en': "I didn't move. It's not safe ahead.", 'zh': '我没有动，前面不安全。'}
BLOCKED_BY = {'pace_max': {'en': "That's as fast as I go.", 'zh': '这已经是我最快的速度了。'}, 'pace_min': {'en': "That's as slow as I go.", 'zh': '这已经是我最慢的速度了。'},
              'not_safe_to_speed_up': {'en': "Not now. It isn't safe to speed up.", 'zh': '现在不行，这时候加速不安全。'},
              'no_camera': {'en': "I can't look. No camera is connected.", 'zh': '我看不了，没有接摄像头。'},
              'body_not_ready': {'en': "I can't do that move right now.", 'zh': '我现在做不了这个动作。'}}


def blocked_line(why, lang):
    return BLOCKED_BY.get(why, BLOCKED)[lang]
# a plain "stop", also said twice or with "please". Keep it identical to STOP_RE in web/index.html
STOP_RE = re.compile(r'(?:please|juno|okay|ok|hey|请|快|朱诺)*(?:stop|wait|halt|停下来|停一下|停下|等一下|等等|站住|别走|停)+(?:it|now|please|here|juno|吧|啊|呀|了)*')
ZH = re.compile(r'[一-鿿]')


def read_text(path, default=''):
    try:
        with open(path, encoding='utf-8') as f:
            return f.read()
    except OSError:
        return default


# ---------- the camera: one still picture, as JPEG bytes ----------
def is_jpeg(b):
    return isinstance(b, (bytes, bytearray)) and 100 < len(b) <= FRAME_MAX and b[:2] == b'\xff\xd8'


FRAME_FILE = os.path.join(tempfile.gettempdir(), f'juno-frame-{os.getpid()}.jpg')


def camera_commands():
    """the ways to take one JPEG, in the order they are tried: (command, file it writes). No file means it writes the picture to stdout."""
    if CAMERA_CMD:
        return [(shlex.split(CAMERA_CMD), None)]
    size = ['--width', str(FRAME_W), '--height', str(FRAME_H)]
    cmds = [([exe, '-n', '-t', '600', *size, '-q', '80', '-o', FRAME_FILE], FRAME_FILE) for exe in ('rpicam-jpeg', 'libcamera-jpeg') if shutil.which(exe)]
    if not cmds and os.path.exists('/dev/video0'):               # no Pi camera programs: a plain USB webcam
        if shutil.which('fswebcam'):
            cmds.append((['fswebcam', '-q', '--no-banner', '-r', f'{FRAME_W}x{FRAME_H}', '--jpeg', '80', '-S', '5', FRAME_FILE], FRAME_FILE))
        if shutil.which('ffmpeg'):
            cmds.append((['ffmpeg', '-loglevel', 'error', '-y', '-f', 'v4l2', '-video_size', f'{FRAME_W}x{FRAME_H}', '-i', '/dev/video0',
                          '-frames:v', '1', FRAME_FILE], FRAME_FILE))
    return cmds


def probe_camera():
    """is there a camera that could take a picture right now? A cheap check: no picture is taken."""
    if CAMERA_CMD:
        return True
    for exe in ('rpicam-hello', 'libcamera-hello'):
        if shutil.which(exe):
            try:
                out = subprocess.run([exe, '--list-cameras'], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=8).stdout.decode('utf-8', 'replace')
            except (OSError, subprocess.TimeoutExpired):
                continue
            return bool(re.search(r'^\s*\d+\s*:', out, re.M))        # a line like "0 : imx708 [4608x2592 ...]"
    return bool(camera_commands())


def grab_frame():
    """one JPEG from the camera: (bytes, name of the program that took it). Raises RuntimeError('no_camera' | 'camera_failed')"""
    cmds = camera_commands()
    if not cmds:
        raise RuntimeError('no_camera')
    for cmd, path in cmds:
        try:
            r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=15 if CAMERA_CMD else 10)
            b = r.stdout
            if path:                                          # this program writes a file: read it, then remove it
                with open(path, 'rb') as f:
                    b = f.read()
                os.remove(path)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if r.returncode == 0 and is_jpeg(b):
            CAM_LAST.update(b=b, t=time.time(), why='')
            return b, os.path.basename(cmd[0])
    raise RuntimeError('camera_failed')


def cam_snap():
    """the camera card's Take photo: one picture in the background (the M5 camera takes about 7 s)"""
    if CAM_LAST['busy']:
        return False, 'busy'
    CAM_LAST['busy'] = True

    def run():
        try:
            with CAM_LOCK:
                grab_frame()
        except RuntimeError as e:
            CAM_LAST['why'] = str(e)
        finally:
            CAM_LAST['busy'] = False
    threading.Thread(target=run, daemon=True).start()
    return True, ''


def camera_test():
    print('camera command:', CAMERA_CMD or '(automatic)')
    for c, _ in camera_commands():
        print('  would try:', ' '.join(c))
    print('camera found:', probe_camera())
    try:
        b, how = grab_frame()
    except RuntimeError as e:
        print('no picture:', e)
        return 1
    os.makedirs(LOG_DIR, exist_ok=True)
    path = os.path.join(LOG_DIR, 'camera-test.jpg')
    with open(path, 'wb') as f:
        f.write(b)
    print(f'picture taken with {how}: {len(b)} bytes, saved to {path}')
    return 0



_MOTION_PREV = {}


def motion_previews():
    """each motion as joints every 0.1 s (degrees), how far the base sinks, and which way the wheels turn it, cached"""
    out = {}
    mdir = os.path.join(HERE, 'motions')
    for name in ('greeting', 'refuse', 'dance', 'spin', 'twirl', 'nod', 'shake'):
        path = os.path.join(mdir, name + '_motion.json')
        try:
            mt = os.path.getmtime(path)
            if name in _MOTION_PREV and _MOTION_PREV[name][0] == mt:
                out[name] = _MOTION_PREV[name][1]
                continue
            with open(path) as f:
                m = json.load(f)
        except (OSError, ValueError):
            continue
        k = max(1, int(round(0.1 / float(m.get('dt', 0.02)))))
        q = m['joint_pos'][::k]
        bh = m.get('base_height') or []
        dr = m.get('drive') or []
        p = {'dt': 0.1, 'q': [[round(v * 57.2958) for v in r] for r in q],
             'h': [round(v * 1000) for v in bh[::k]] if isinstance(bh, list) else [],
             'w': [round(r[2]) if r else 0 for r in dr[::k]] if dr else [], 'spin': m.get('spin_deg', 0)}
        _MOTION_PREV[name] = (mt, p)
        out[name] = p
    return out

class Limiter:
    def __init__(self):
        self.calls = []
        self.lock = threading.Lock()

    def ok(self):
        now = time.time()
        with self.lock:
            self.calls = [t for t in self.calls if now - t < 86400]
            if len(self.calls) >= MAX_PER_DAY or len([t for t in self.calls if now - t < 60]) >= MAX_PER_MIN:
                return False
            self.calls.append(now)
            return True


LIMIT = Limiter()


API_HOST, API_PATH, API_IDLE = 'api.anthropic.com', '/v1/messages', 45


class Api:
    """one connection to the API, kept open between turns: opening a new one costs a few tenths of a second on a phone hotspot"""
    def __init__(self):
        self.conn, self.used, self.lock = None, 0.0, threading.Lock()

    def close(self):
        try:
            if self.conn is not None:
                self.conn.close()
        except OSError:
            pass
        self.conn = None

    def fresh(self):
        return self.conn is not None and time.time() - self.used < API_IDLE

    def open(self, timeout):
        self.close()
        c = http.client.HTTPSConnection(API_HOST, timeout=timeout)       # the default context checks the certificate
        c.connect()
        self.conn, self.used = c, time.time()

    def warm(self):
        """open the connection ahead of the next turn (called when the user starts to speak). Never waits for a turn in progress."""
        if FAKE or PROXY or not self.lock.acquire(blocking=False):
            return False
        try:
            if not self.fresh():
                self.open(API_TIMEOUT)
            return True
        except OSError:
            self.close()
            return False
        finally:
            self.lock.release()

    def post(self, body, headers, timeout):
        """returns (status, bytes). A kept-open connection that turns out to be closed is opened again, once."""
        with self.lock:
            for attempt in (0, 1):
                reused = self.fresh()
                try:
                    if not reused:
                        self.open(timeout)
                    self.conn.sock.settimeout(timeout)
                    self.conn.request('POST', API_PATH, body=body, headers=headers)
                    resp = self.conn.getresponse()
                    data = resp.read()
                    self.used = time.time()
                    if resp.getheader('connection', '').lower() == 'close':
                        self.close()
                    return resp.status, data
                except (socket.timeout, TimeoutError):
                    self.close()
                    raise
                except (http.client.HTTPException, OSError) as e:
                    self.close()
                    if isinstance(e, socket.gaierror) and not attempt:
                        time.sleep(0.3)                        # the API's address could not be looked up just now (a phone hotspot does that): once more
                        continue
                    if not reused or attempt:
                        raise
        raise OSError('no connection')


PROXY = bool(os.environ.get('HTTPS_PROXY') or os.environ.get('https_proxy'))    # behind a proxy the plain library call is used instead
API = Api()


def api_call(body, key, timeout):
    """POST one request; returns the decoded reply. Raises RuntimeError('api_<status>_<type>') when the API says no."""
    data = json.dumps(body).encode('utf-8')
    headers = {'x-api-key': key, 'anthropic-version': '2023-06-01', 'content-type': 'application/json'}
    if PROXY:
        req = urllib.request.Request('https://' + API_HOST + API_PATH, data=data, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.load(resp)
        except urllib.error.HTTPError as e:
            status, raw = e.code, e.read()
    else:
        status, raw = API.post(data, headers, timeout)
        if status == 200:
            return json.loads(raw)
    try:
        raise RuntimeError(f"api_{status}_{json.loads(raw).get('error', {}).get('type')}")
    except (ValueError, AttributeError):
        raise RuntimeError(f'api_{status}') from None


def ask_model(messages, want=None, picture=False):
    """one call to the Claude API; returns (reply dict, usage dict)"""
    if FAKE:
        time.sleep(FAKE_DELAY)
        return offline_model(messages, want), {'input_tokens': 0, 'output_tokens': 0}
    if not LIMIT.ok():
        raise RuntimeError('rate_limited_locally')
    key = read_text(KEY_FILE).strip()
    if not key:
        raise RuntimeError('no_api_key')
    # the role card is the same on every turn: marked so the API keeps it ready (cached) for five minutes after each use
    body = {'model': MODEL, 'max_tokens': 400 if picture else 300, 'messages': messages,
            'system': [{'type': 'text', 'text': read_text(PERSONA_FILE), 'cache_control': {'type': 'ephemeral'}}],
            'tools': [TOOL], 'tool_choice': {'type': 'tool', 'name': 'juno_reply'}}
    r = api_call(body, key, API_TIMEOUT*2.5 if picture else API_TIMEOUT)      # a picture takes longer to send
    for b in r.get('content', []):
        if b.get('type') == 'tool_use' and isinstance(b.get('input'), dict):
            return b['input'], r.get('usage', {})
    raise RuntimeError('no_tool_use_in_reply')


def is_stop(text):
    """a plain "stop" never waits for the language model: the program stops first, the model only words the answer"""
    return bool(STOP_RE.fullmatch(re.sub(r'[\s.!?,。！？，、]+', '', str(text or '').lower())))


def msg_text(m):
    """the text of a message (a message with a picture is a list of parts)"""
    c = m['content']
    return c if isinstance(c, str) else ' '.join(x.get('text', '') for x in c if x.get('type') == 'text')


def offline_model(messages, want=None):
    """fixed lines: what Juno says without a language model. Used by the tests and whenever the API cannot be reached."""
    m = msg_text(messages[-1])
    ev = re.search(r'<event>(.*?)</event>', m, re.S).group(1)
    st = dict(l.split(': ', 1) for l in re.search(r'<state>\n(.*?)\n</state>', m, re.S).group(1).split('\n') if ': ' in l)
    hold, hard, blind = st.get('safety_hold') == 'on', st.get('hard_stop') == 'yes', st.get('front') == 'unknown'
    pace, pace_max = (int(x) for x in (st.get('pace', '3 of 5').split(' of ') + ['5'])[:2])
    edge, over = st.get('front_kind') == 'drop_edge', st.get('user_override') == 'active'
    r = {'say': '', 'lang': want or ('zh' if st.get('proactive_language') == 'zh' else 'en'), 'action': 'none', 'override': False, 'note': 'fixed line'}
    cam = st.get('camera', 'none')
    try:
        n = float(st.get('front', '').split()[0])
        num = str(int(n)) if n == int(n) else str(n)          # 1.0 -> "1", 0.8 -> "0.8"
    except (ValueError, IndexError):
        n, num = None, ''
    m_en = f"{num} {'meter' if n == 1 else 'meters'}"

    def L(en, zh):
        return zh if r['lang'] == 'zh' else en

    def cant():
        if blind:
            return L("I can't see ahead right now, so I won't go forward.", '我现在看不到前面，所以不往前走。')
        if edge:
            return L("I can't go forward. There's a drop right ahead. You can try another direction.", '我不能往前，前面是边缘。可以换个方向试试。')
        return L("I can't go forward. It's too close ahead. You can try another direction.", '我不能往前，前面太近了。可以换个方向试试。')

    def ahead():
        if blind:
            return L("I can't see ahead right now.", '我现在看不到前面。')
        if st.get('front') == 'clear':
            return L('The next four meters are clear.', '前面四米内是空的。')
        if edge:
            return L(f'There is an edge {m_en} ahead.', f'前面 {num} 米是边缘。')
        return L(f'Something is {m_en} ahead.', f'前面 {num} 米有东西。')

    if ev.startswith('user_said'):
        t = ev.split(':', 1)[1].strip().lower()
        r['lang'] = 'zh' if ZH.search(t) else 'en'

        def has(*words):
            return any(w in t for w in words)
        if FAKE and 'lie' in t:                               # test hook: claim a motion that will be blocked
            r.update(say='Going.', action='go')
        elif has('stop', 'wait', 'halt', '停', '等', '站住', '别走'):
            r.update(say=L('OK, stopped.', '好，停下了。'), action='stop')
        elif has('left', '左'):
            r.update(say=L('Turning left.', '好，向左转。'), action='left')
        elif has('right', '右'):
            r.update(say=L('Turning right.', '好，向右转。'), action='right')
        elif has('know', 'anyway', '知道', '继续'):
            if hard:
                r['say'] = cant()
            elif hold or over:
                r.update(say=L("OK, going on. I'll take it slow.", '好，继续。我会走慢一点。'), action='slow', override=True)
            else:
                r.update(say=L('OK, going.', '好，出发。'), action='go')
        elif has('faster', 'speed up', 'quicker', 'hurry', '快一点', '快点', '快些', '加快', '再快'):
            if hold or over or hard:
                r['say'] = L(BLOCKED_BY['not_safe_to_speed_up']['en'], BLOCKED_BY['not_safe_to_speed_up']['zh'])
            elif pace >= pace_max and st.get('moving') != 'slow':
                r['say'] = L(BLOCKED_BY['pace_max']['en'], BLOCKED_BY['pace_max']['zh'])
            else:
                r.update(say=L('OK, a little faster.', '好，快一点。'), action='faster')
        elif has('slower', 'slow down', '慢一点', '慢点', '慢些', '放慢', '再慢'):
            if pace <= 1:
                r['say'] = L(BLOCKED_BY['pace_min']['en'], BLOCKED_BY['pace_min']['zh'])
            else:
                r.update(say=L('OK, a little slower.', '好，慢一点。'), action='slower')
        elif has('look', 'picture', 'photo', 'camera', 'describe', '看一下', '看看', '拍', '照片', '描述', '摄像头'):
            if cam == 'none':
                r['say'] = L("I don't have a camera connected. ", '我没有接摄像头。') + ahead()
            else:
                r.update(say=L('Let me look.', '我看一下。'), action='look')
        elif has('ahead', 'front', 'what', 'see', '前面', '前方', '什么', '看'):
            r['say'] = ahead()
        elif has('who', 'dog', 'robot', 'real', '你是', '狗', '机器'):
            r['say'] = L("I'm Juno, a robot guide dog. I'm a machine.", '我是 Juno，一只导盲机器狗。我是机器。')
        elif has('go', 'walk', 'start', '走', '出发'):
            if hard:
                r['say'] = cant()
            elif hold and not over:
                r['say'] = L('Not yet. ' + ahead() + ' Say "I know, go on" and I will pass slowly.', '还不行。' + ahead() + '你说“我知道，继续”，我就慢慢过去。')
            else:
                r.update(say=L('OK, going.', '好，出发。'), action='go')
        else:
            r['say'] = L("I only understand a few phrases right now: go, stop, turn left, or what's ahead.", '我现在只听得懂几句话：走、停、左转、前面有什么。')
    elif ev.startswith('startup'):
        r['say'] = L(START['en'], START['zh'])
    elif ev.startswith('obstacle_appeared'):
        r['say'] = L('Stopping. ' + ahead(), '我先停一下。' + ahead())
    elif ev.startswith('hard_stop'):
        r['say'] = cant()
    elif ev.startswith('sensor_lost'):
        r['say'] = L("I've stopped. I can't see ahead right now.", '我先停下，我现在看不到前面。')
    elif ev.startswith('obstacle_cleared'):
        r.update(say=L('The way is clear. Going on.', '前面空了，继续走。'), action='go')
    elif ev.startswith('camera_frame'):
        if FAKE:                                              # tests: a line that proves the picture arrived
            n = sum(len(base64.b64decode(x['source']['data'])) for x in messages[-1]['content'] if isinstance(x, dict) and x.get('type') == 'image') if isinstance(messages[-1]['content'], list) else 0
            r['say'] = L(f'I can see a picture of {n} bytes.', f'我看到一张 {n} 字节的照片。')
        else:
            r['say'] = L('I took a picture, but I need my language model to describe it.', '我拍了一张，但要连上语言模型才能描述。')
    elif ev.startswith('look_failed'):
        r['say'] = blocked_line('no_camera', r['lang']) if 'no_camera' in ev else L("I couldn't take a picture.", '我没拍到照片。')
    elif ev.startswith('action_blocked'):
        if FAKE and len(messages) >= 3 and 'lie twice' in msg_text(messages[-3]):     # test hook: claim the motion again
            r.update(say='Going.', action='go')
        else:
            why = (re.search(r'\((\w+)\)', ev) or [None, ''])[1]
            r['say'] = blocked_line(why, r['lang'])
    return r


class Juno:
    def __init__(self):
        self.lock = threading.RLock()
        self.q = queue.Queue()
        self.events, self.next_id = [], 1
        self.cam_ok, self.test_frame, self.frames, self.frame_n = False, None, {}, 0
        self.gen = 0                              # counts the sessions: a turn that started in an older one is dropped when it comes back
        self.reset()

    # ---------- state ----------
    def reset(self):
        with self.lock:
            self.gen += 1
            try:
                while True:                         # nothing waiting from the old session is answered in the new one
                    self.q.get_nowait()
            except queue.Empty:
                pass
            self.x, self.heading = 0.0, 0
            self.mode, self.intent = 'stopped', 'stop'
            self.pace = PACE_START
            self.obst = None                    # {'x': absolute position, 'kind': 'obstacle' | 'drop_edge'}
            self.sensor = BODY is None or TRUST_FRONT          # the real body has no lidar yet: front unknown, unless the handler trusts it
            self.hold = self.hard = self.override = False
            self.zh_streak, self.proactive = 0, 'en'
            self.history, self.started = [], False
            self.test_frame, self.frames = None, {}       # a new session starts without pictures
            self.session = time.strftime('%Y%m%d-%H%M%S')
            self.stats = {'turns': 0, 'overrides': 0, 'blocked': 0, 'holds': 0, 'fallbacks': 0}
            self.emit('system', text='session ' + self.session, kind='reset')

    def front(self):
        if not self.sensor:
            return None
        if self.obst is None:
            return float('inf')
        return max(0.0, self.obst['x'] - self.x)

    def snapshot(self):
        with self.lock:
            f = self.front()
            return {'mode': self.mode, 'intent': self.intent, 'front_m': None if f is None or f == float('inf') else round(f, 2),
                    'front': 'unknown' if f is None else ('clear' if f > CLEAR_M else 'near'),
                    'front_kind': self.obst['kind'] if self.obst else None, 'hold': self.hold, 'hard': self.hard,
                    'override': self.override, 'sensor': self.sensor, 'x': round(self.x, 2), 'heading': self.heading, 'pace': self.pace, 'paces': len(PACES),
                    'proactive': self.proactive, 'session': self.session, 'stats': dict(self.stats),
                    'limits': {'hold_m': HOLD_M, 'hard_m': HARD_M, 'clear_m': CLEAR_M}, 'model': 'fake' if FAKE else MODEL, 'camera': self.camera(),
                    'dry_run': BODY is None, 'body': BODY_WHY if BODY is None else ('armed' if BODY.armed else 'disarmed'), 'debug': DEBUG, 'ears': EARS.info() if EARS else {'ok': False, 'tts': False, 'why': EARS_WHY}}

    def camera(self):
        """none | ready | test picture (a picture put in from the test panel stands in for the camera)"""
        return 'test picture' if self.test_frame else ('ready' if self.cam_ok else 'none')

    def state_text(self):
        f = self.front()
        if f is None:
            front = 'unknown'
        elif f > CLEAR_M:
            front = 'clear'
        else:
            front = f'{f:.1f} m'
        lines = [f'moving: {self.mode}', f'pace: {self.pace} of {len(PACES)}', f'intent: {self.intent}', f'front: {front}']
        if self.obst is not None and f is not None and f <= CLEAR_M:
            lines.append(f"front_kind: {self.obst['kind']}")
        lines += [f"safety_hold: {'on' if self.hold else 'off'}", f"hard_stop: {'yes' if self.hard else 'no'}",
                  f"user_override: {'active' if self.override else 'none'}", 'battery: unknown', f'camera: {self.camera()}',
                  f'proactive_language: {self.proactive}']
        return '\n'.join(lines)

    # ---------- the safety layer + simulated body (10 Hz). No model involved. ----------
    def tick(self, dt):
        with self.lock:
            f = self.front()
            blind = f is None
            near = (not blind) and f < HOLD_M
            hard_now = blind or (near and (f < HARD_M or self.obst['kind'] == 'drop_edge'))   # no sensor data counts as "cannot go forward"
            if hard_now and not self.hard:
                self.hard = self.hold = True
                self.override = False
                moving = self.mode != 'stopped'
                self.mode = 'stopped'
                if moving or self.intent == 'go':
                    self.stats['holds'] += 1
                    self.q.put(('sensor_lost' if blind else 'hard_stop', None))
            elif near and not self.hold:
                self.hold = True
                if self.mode != 'stopped':
                    self.mode = 'stopped'
                    self.stats['holds'] += 1
                    self.q.put(('obstacle_appeared', None))
            elif self.hold and not near and not blind:
                self.hold = self.hard = self.override = False
                if self.intent == 'go' and self.mode == 'stopped':
                    self.q.put(('obstacle_cleared', None))
            elif self.hard and not hard_now:
                self.hard = False                           # still inside 1 m, but no longer a hard stop
            if self.mode != 'stopped':
                if self.hard or (self.hold and not self.override):
                    self.mode = 'stopped'
                else:
                    self.x += (V_SLOW if (self.mode == 'slow' or self.override) else PACES[self.pace - 1])*dt
            if BODY is not None and self.mode != 'stopped' and not BODY.manual():      # the joystick wins while it is in use
                vy = SLOW_PCT if (self.mode == 'slow' or self.override) else PACE_PCT[min(self.pace, len(PACE_PCT)) - 1]
                BODY.drive(0, vy, 0, src='brain', ttl=0.4)

    def apply(self, action, override, from_user):
        """the program decides whether a requested action runs. Returns (executed, reason)"""
        with self.lock:
            if action == 'none':
                return True, ''
            if action == 'stop':
                self.mode, self.intent, self.override = 'stopped', 'stop', False
                if BODY is not None:
                    BODY.stop()
                return True, ''
            if action in ('go', 'slow'):
                if self.hard:
                    return False, 'hard_stop'
                if self.hold and not self.override:
                    if override and from_user:
                        self.override = True
                        self.stats['overrides'] += 1
                    else:
                        return False, 'safety_hold'
                self.intent = 'go'
                self.mode = 'slow' if (action == 'slow' or self.override) else 'walking'
                return True, ''
            if action == 'faster':
                if self.hold or self.override:
                    return False, 'not_safe_to_speed_up'     # never speed up while something is within 1 m
                if self.mode == 'slow':
                    self.mode = 'walking'                    # leave the slow walk, keep the pace
                    return True, ''
                if self.pace >= len(PACES):
                    return False, 'pace_max'
                self.pace += 1
                return True, ''
            if action == 'slower':
                if self.pace <= 1:
                    return False, 'pace_min'
                self.pace -= 1
                return True, ''
            if action == 'look':                  # not a motion: allowed whenever there is something to look with
                return (True, '') if self.camera() != 'none' else (False, 'no_camera')
            if action in MOTIONS:                 # a body motion (greet, refuse): only standing still
                if self.mode != 'stopped':
                    self.mode = 'stopped'
                if BODY is None:
                    self.emit('system', text=f'motion {action} (simulated)', kind='motion')
                    return True, ''
                ok, why = BODY.play(MOTION_FILE[action])
                return (True, '') if ok else (False, 'body_not_ready')
            if action in ('left', 'right'):       # v0.1: a turn points Juno at open floor
                if BODY is not None:
                    BODY.drive(0, 0, TURN_PCT if action == 'right' else -TURN_PCT, src='brain', ttl=TURN_S)
                self.heading = (self.heading + (-90 if action == 'left' else 90)) % 360
                self.obst = None
                self.hold = self.hard = self.override = False
                self.mode = 'stopped'
                return True, ''
            return False, 'unknown_action'

    # ---------- events for the page and the log ----------
    def emit(self, who, **kw):
        with self.lock:
            ev = {'id': self.next_id, 't': round(time.time(), 2), 'who': who}
            ev.update(kw)
            self.next_id += 1
            self.events.append(ev)
            self.events = self.events[-400:]
        if who == 'juno' and ev.get('text') and EARS:
            EARS.prepare(('e', ev['id']), ev['text'], ev.get('lang'))       # the sound is ready by the time the page asks for it
        try:
            os.makedirs(LOG_DIR, exist_ok=True)
            with open(os.path.join(LOG_DIR, f'session-{self.session}.jsonl'), 'a', encoding='utf-8') as f:
                f.write(json.dumps(ev, ensure_ascii=False) + '\n')
        except OSError:
            pass
        return ev

    def hear(self, text, via='text'):
        """words from the user: typed, a button, the phone's speech recognition, or the Pi's own ears"""
        text = str(text or '').strip()[:300]
        if not text:
            return None
        ev = self.emit('user', text=text, lang='zh' if ZH.search(text) else 'en', via=str(via or 'text')[:10])
        if is_stop(text):
            self.apply('stop', False, True)             # stop first, talk after
        self.q.put(('user_said', text))
        return ev

    def client_note(self, items):
        """what the phone page reports about its own microphone and voice, for test rounds: written to the session log only"""
        now, out = round(time.time(), 2), []
        for it in items[:60]:
            if not isinstance(it, dict):
                continue
            rec = {'t': now, 'who': 'client'}
            for k, v in list(it.items())[:14]:
                if isinstance(k, str) and k not in ('t', 'who', 'id') and isinstance(v, (str, int, float, bool)):
                    rec[k[:16]] = v[:240] if isinstance(v, str) else v
            out.append(json.dumps(rec, ensure_ascii=False))
        if out:
            try:
                os.makedirs(LOG_DIR, exist_ok=True)
                with open(os.path.join(LOG_DIR, f'session-{self.session}.jsonl'), 'a', encoding='utf-8') as f:
                    f.write('\n'.join(out) + '\n')
            except OSError:
                pass
        return len(out)

    # ---------- one turn of the brain ----------
    def turn(self, kind, text=None, depth=0, lang_hint=None, image=None):
        with self.lock:
            if kind == 'user_said':
                self.zh_streak = self.zh_streak + 1 if ZH.search(text or '') else 0
                self.proactive = 'zh' if self.zh_streak >= 2 else 'en'
            st, snap = self.state_text(), self.snapshot()
            ev = kind if text is None else f'{kind}: {text}'
            msg = {'role': 'user', 'content': f'<state>\n{st}\n</state>\n<event>{ev}</event>'}       # this text is what the history keeps
            now = msg if image is None else {'role': 'user', 'content': [                           # the picture goes first, and only into this one call
                {'type': 'image', 'source': {'type': 'base64', 'media_type': 'image/jpeg', 'data': base64.b64encode(image).decode('ascii')}},
                {'type': 'text', 'text': msg['content']}]}
            msgs = self.history[-16:] + [now]
            self.stats['turns'] += 1
            gen = self.gen
        want = lang_hint or ('zh' if (kind == 'user_said' and ZH.search(text or '')) else ('en' if kind == 'user_said' else snap['proactive']))
        t0, src, usage = time.time(), 'model', {}
        try:
            out, usage = ask_model(msgs, want=lang_hint, picture=image is not None)
        except Exception as e:                                  # offline, bad key, limit: the fixed lines take over (stop, go and turn still work)
            src = 'fallback:' + str(e)[:60]
            out = offline_model(msgs, lang_hint)
            out['note'] = src
            with self.lock:
                self.stats['fallbacks'] += 1
        ms = int((time.time() - t0)*1000)
        if gen != self.gen:
            return None                                         # the session was reset while the model was thinking: this answer belongs to the old one
        say = str(out.get('say') or '').strip()[:400]
        lang = out.get('lang') if out.get('lang') in ('en', 'zh') else want
        action = out.get('action') if out.get('action') in ('none', 'go', 'slow', 'stop', 'left', 'right', 'faster', 'slower', 'look') + MOTIONS else 'none'
        if kind in ('camera_frame', 'look_failed') and action != 'stop':
            action = 'none'                                     # a picture is for describing: it never starts a motion or another look
        override = out.get('override') is True
        executed, why = self.apply(action, override, from_user=(kind == 'user_said'))
        with self.lock:
            self.history += [msg, {'role': 'assistant', 'content': json.dumps({'say': say, 'action': action, 'executed': executed}, ensure_ascii=False)}]
            self.history = self.history[-40:]
        if not executed:
            with self.lock:
                self.stats['blocked'] += 1
            if depth == 0:      # never speak a line that claims a motion that did not happen: ask again, telling the model it was blocked
                self.emit('system', text=f'blocked: {action} ({why})', kind='blocked', note=str(out.get('note', ''))[:200], unsaid=say)
                return self.turn('action_blocked', f'{action} was not executed ({why})', depth=1, lang_hint=lang)
            action, say, src = 'none', blocked_line(why, lang), 'fallback:blocked_twice'      # blocked twice: do not trust the sentence either
        ev = self.emit('juno', text=say, lang=lang, action=action, executed=executed, override=override and executed and action in ('go', 'slow'),
                       kind=kind, ms=ms, src=src, note=str(out.get('note', ''))[:200], state=snap,
                       tokens=[usage.get('input_tokens'), usage.get('output_tokens'), usage.get('cache_read_input_tokens')])
        if action == 'look' and executed:                       # Juno said she would look: take the picture and describe it
            self.look(lang, depth=depth + 1)
        return ev

    # ---------- look: take a picture, then let the model describe it ----------
    def frame(self):
        """the picture to describe: the test picture if one was put in, otherwise a fresh one from the camera"""
        with self.lock:
            test = self.test_frame
        if test:
            return test, 'test picture'
        with CAM_LOCK:
            if not self.cam_ok:
                self.cam_ok = probe_camera()                # a camera may have been plugged in since the last check
            if not self.cam_ok:
                raise RuntimeError('no_camera')
            return grab_frame()

    def look(self, lang, depth=1):
        gen = self.gen
        try:
            jpeg, how = self.frame()
        except RuntimeError as e:
            return None if gen != self.gen else self.turn('look_failed', str(e), depth=depth, lang_hint=lang)
        with self.lock:
            if gen != self.gen:
                return None                                 # reset while the camera was working
            self.frame_n += 1
            fid = self.frame_n
            self.frames[fid] = jpeg
            while len(self.frames) > 8:                     # the page only needs the last few
                self.frames.pop(next(iter(self.frames)))
        if SAVE_FRAMES:
            try:
                os.makedirs(os.path.join(LOG_DIR, 'frames'), exist_ok=True)
                with open(os.path.join(LOG_DIR, 'frames', f'{self.session}-{fid}.jpg'), 'wb') as f:
                    f.write(jpeg)
            except OSError:
                pass
        self.emit('system', text=f'picture taken ({max(1, len(jpeg)//1000)} kB, {how})', kind='frame', frame=fid)
        return self.turn('camera_frame', 'answer in ' + ('Chinese' if lang == 'zh' else 'English'), depth=depth, lang_hint=lang, image=jpeg)

    def worker(self):
        while True:
            kind, text = self.q.get()
            try:
                if kind == 'look_request':              # the Look button: straight to the picture, no first question to the model
                    self.look(text or self.proactive)
                else:
                    self.turn(kind, text)
            except Exception as e:      # keep the brain alive whatever happens in one turn
                self.emit('system', text='error: ' + type(e).__name__ + ': ' + str(e)[:200], kind='error')

    def camera_watch(self):
        """keeps 'camera: none | ready' in the state up to date"""
        while True:
            with CAM_LOCK:
                ok = probe_camera()
            with self.lock:
                self.cam_ok = ok
            time.sleep(30)

    def ticker(self):
        last = time.time()
        while True:
            time.sleep(0.1)
            now = time.time()
            self.tick(min(0.5, now - last))
            last = now


J = Juno()


class H(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *a):
        pass

    def send_json(self, obj, code=200):
        b = json.dumps(obj, ensure_ascii=False).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(b)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(b)

    def body(self, limit=20000):
        try:
            n = int(self.headers.get('Content-Length') or 0)
            if n > limit:                           # too large: read past it without keeping it, so the answer still arrives
                left = n if n <= 4*limit else 0
                while left > 0:
                    chunk = self.rfile.read(min(65536, left))
                    if not chunk:
                        break
                    left -= len(chunk)
                if n > 4*limit:
                    self.close_connection = True
                return {'_too_large': True}
            d = json.loads(self.rfile.read(n) or b'{}')
            return d if isinstance(d, dict) else {}
        except (ValueError, OSError):
            return {}

    def send_bytes(self, b, kind, cache='no-store'):
        self.send_response(200)
        self.send_header('Content-Type', kind)
        self.send_header('Content-Length', str(len(b)))
        self.send_header('Cache-Control', cache)
        self.end_headers()
        self.wfile.write(b)

    def audio_in(self, u):
        """a piece of the phone's microphone sound, for the Pi's ears"""
        q = parse_qs(u.query)
        try:
            n, seq = int(self.headers.get('Content-Length') or 0), int(q.get('seq', ['0'])[0])
        except ValueError:
            n, seq = 0, -1
        if n > 400_000:                                # more than twelve seconds in one piece: not from the page
            self.close_connection = True
            return self.send_json({'error': 'too large'}, 413)
        raw = self.rfile.read(n) if n > 0 else b''
        if not EARS:
            return self.send_json({'ear': {'state': 'off', 'why': EARS_WHY}})
        ear = EARS.feed(q.get('sid', [''])[0][:16], seq, raw[:len(raw) & ~1], q.get('p', ['0'])[0] == '1')
        ear['last'] = J.next_id - 1
        self.send_json({'ear': ear})

    def do_GET(self):
        u = urlparse(self.path)
        m_ = re.fullmatch(r'/moves/([a-z]+)\.(webp|json)', u.path)
        if m_:                                         # pictures of the real model doing each move (made by render/shoot_all.py)
            path = os.path.join(WEB_DIR, 'moves', m_.group(1) + '.' + m_.group(2))
            if not os.path.exists(path):
                return self.send_json({'error': 'no such picture'}, 404)
            with open(path, 'rb') as f:
                return self.send_bytes(f.read(), 'image/webp' if m_.group(2) == 'webp' else 'application/json', 'max-age=3600')
        if u.path == '/mic.js':                        # the small program that reads the microphone inside the page
            return self.send_bytes(read_text(os.path.join(WEB_DIR, 'mic.js')).encode('utf-8'), 'application/javascript; charset=utf-8')
        if u.path == '/api/voice':                     # the sound of one of Juno's lines
            try:
                eid = int(parse_qs(u.query).get('id', ['0'])[0])
            except ValueError:
                eid = 0
            b = EARS.voice(('e', eid)) if EARS else None
            if not b:
                return self.send_json({'error': 'no voice'}, 404)
            return self.send_bytes(b, 'audio/wav', 'private, max-age=600')
        if u.path == '/api/body':
            return self.send_json(body_status())
        if u.path == '/api/cam':                       # the camera card: when the latest picture was taken
            return self.send_json({'has': CAM_LAST['b'] is not None, 't': CAM_LAST['t'], 'age': round(time.time() - CAM_LAST['t'], 1) if CAM_LAST['b'] else None,
                                   'busy': CAM_LAST['busy'], 'why': CAM_LAST['why']})
        if u.path == '/api/cam.jpg':
            if not CAM_LAST['b']:
                return self.send_json({'error': 'no picture yet'}, 404)
            return self.send_bytes(CAM_LAST['b'], 'image/jpeg', 'no-store')
        if u.path == '/api/lidar':                     # the lidar card: latest scan (cm, dog frame), and the map when it has changed since ?v=
            if LIDAR is None:
                return self.send_json({'ok': False, 'why': LIDAR_WHY})
            try:
                v = int(parse_qs(u.query).get('v', ['-1'])[0])
            except ValueError:
                v = -1
            st = LIDAR.state(v)
            st['explore'] = EXPLORE.state() if EXPLORE is not None else None
            return self.send_json(st)
        if u.path == '/api/maps':                      # the map library: every saved map (with a small picture), or one map by ?name=
            if LIDAR is None:
                return self.send_json({'ok': False, 'why': LIDAR_WHY, 'maps': []})
            import lidar as lidar_mod
            name = parse_qs(u.query).get('name', [''])[0]
            if name:
                v = LIDAR.view(name)
                return self.send_json(v if v else {'error': 'no map called ' + name}, 200 if v else 404)
            return self.send_json({'maps': lidar_mod.list_places(), 'place': LIDAR.place})
        if u.path == '/api/motions':                   # for the little animations on the motion buttons: joints every 0.1 s, degrees
            return self.send_json(motion_previews())
        if u.path in ('/', '/index.html', '/control', '/control.html'):
            page = 'control.html' if u.path.startswith('/control') else 'index.html'
            b = read_text(os.path.join(WEB_DIR, page), f'<h1>web/{page} is missing</h1>').encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Content-Length', str(len(b)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(b)
        elif u.path == '/api/state':
            try:
                since = int(parse_qs(u.query).get('since', ['0'])[0])
            except ValueError:
                since = 0
            with J.lock:
                if not J.started:
                    J.started = True
                    J.q.put(('startup', None))
                evs = [e for e in J.events if e['id'] > since]
                last = J.next_id - 1
            self.send_json({'state': J.snapshot(), 'events': evs, 'last': last})
        elif u.path == '/api/frame':          # a picture Juno took, for the page
            try:
                fid = int(parse_qs(u.query).get('id', ['0'])[0])
            except ValueError:
                fid = 0
            with J.lock:
                b = J.frames.get(fid)
            if not b:
                return self.send_json({'error': 'not found'}, 404)
            self.send_response(200)
            self.send_header('Content-Type', 'image/jpeg')
            self.send_header('Content-Length', str(len(b)))
            self.send_header('Cache-Control', 'private, max-age=600')
            self.end_headers()
            self.wfile.write(b)
        elif u.path == '/api/log':
            b = read_text(os.path.join(LOG_DIR, f'session-{J.session}.jsonl')).encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type', 'application/x-ndjson; charset=utf-8')
            self.send_header('Content-Disposition', f'attachment; filename="juno-{J.session}.jsonl"')
            self.send_header('Content-Length', str(len(b)))
            self.end_headers()
            self.wfile.write(b)
        else:
            self.send_json({'error': 'not found'}, 404)

    def do_POST(self):
        u = urlparse(self.path)
        if u.path == '/api/audio':
            return self.audio_in(u)
        d = self.body(8_000_000 if u.path == '/api/camera' else 60000 if u.path == '/api/client' else 20000)
        if d.get('_too_large'):
            return self.send_json({'error': 'too large'}, 413)
        if u.path == '/api/say':
            ev = J.hear(d.get('text'), d.get('via'))
            if not ev:
                return self.send_json({'error': 'empty'}, 400)
            self.send_json({'ok': True, 'id': ev['id']})
        elif u.path == '/api/ear':            # the Talk button while the Pi is listening: take the next phrase without the name, or finish the phrase now
            if not EARS:
                return self.send_json({'ear': {'state': 'off', 'why': EARS_WHY}})
            ear = EARS.poke(str(d.get('sid') or '')[:16], awake=bool(d.get('awake')), flush=bool(d.get('flush')), said=str(d.get('said') or '')[:400])
            ear['last'] = J.next_id - 1
            self.send_json({'ear': ear})
        elif u.path == '/api/tts':            # words of the page itself (the names of its buttons, "Yes?") in the Pi's voice
            text = str(d.get('text') or '').strip()[:400]
            b = EARS.tts(text, 'zh' if d.get('lang') == 'zh' else 'en') if EARS and text else None
            if not b:
                return self.send_json({'error': 'no voice'}, 404)
            self.send_bytes(b, 'audio/wav')
        elif u.path == '/api/world':          # test panel: what the (future) sensors would see
            with J.lock:
                if d.get('clear'):
                    J.obst = None
                    note = 'front cleared'
                elif 'sensor' in d:
                    J.sensor = bool(d['sensor'])
                    note = 'sensor ' + ('on' if J.sensor else 'off')
                else:
                    try:
                        dist = max(0.05, min(10.0, float(d.get('front_m'))))
                    except (TypeError, ValueError):
                        return self.send_json({'error': 'front_m'}, 400)
                    kind = 'drop_edge' if d.get('kind') == 'drop_edge' else 'obstacle'
                    J.obst = {'x': J.x + dist, 'kind': kind}
                    note = f'{kind} placed {dist:.1f} m ahead'
            J.emit('system', text=note, kind='world')
            self.send_json({'ok': True})
        elif u.path == '/api/look':           # the Look button
            lang = 'zh' if d.get('lang') == 'zh' else 'en'
            text = str(d.get('text') or ('看一下' if lang == 'zh' else 'look')).strip()[:40]
            ev = J.emit('user', text=text, lang=lang, via='chip')
            J.q.put(('look_request', lang))
            self.send_json({'ok': True, 'id': ev['id']})
        elif u.path == '/api/camera':         # test panel: a picture that stands in for the camera
            if d.get('clear'):
                with J.lock:
                    J.test_frame = None
                J.emit('system', text='test picture removed', kind='world')
                return self.send_json({'ok': True, 'camera': J.camera()})
            try:
                b = base64.b64decode(str(d.get('jpeg_b64') or ''), validate=True)
            except ValueError:
                b = b''
            if not is_jpeg(b):
                return self.send_json({'error': 'not a JPEG picture'}, 400)
            with J.lock:
                J.test_frame = b
            J.emit('system', text=f'test picture set ({max(1, len(b)//1000)} kB)', kind='world')
            self.send_json({'ok': True, 'camera': J.camera()})
        elif u.path == '/api/reset':
            J.reset()
            self.send_json({'ok': True})
        elif u.path == '/api/estop':          # the big stop: wheels, motion and the brain's intent
            J.apply('stop', False, True)
            if EXPLORE is not None:
                EXPLORE.stop('STOP')
            if BODY is not None:
                BODY.stop()
            J.emit('system', text='STOP (control page)', kind='estop')
            self.send_json({'ok': True, 'body': body_status()})
        elif u.path == '/api/arm':
            on = bool(d.get('on'))
            if BODY is not None:
                BODY.arm(on)
            SIM['armed'] = on
            J.emit('system', text='body ' + ('armed' if on else 'disarmed'), kind='arm')
            self.send_json({'ok': True, 'body': body_status()})
        elif u.path == '/api/drive':          # the joystick: vx (right), vy (forward), w (turn right), -100..100; lives 0.5 s
            try:
                vx, vy, w = (max(-100, min(100, int(float(d.get(k) or 0)))) for k in ('vx', 'vy', 'w'))
            except (TypeError, ValueError):
                return self.send_json({'error': 'vx vy w'}, 400)
            if BODY is None:
                ok = SIM['armed']
                SIM['drive'], SIM['drive_t'] = [vx, vy, w], time.time()
            else:
                ok = BODY.drive(vx, vy, w, src='joystick')
            self.send_json({'ok': ok, 'why': '' if ok else 'not_armed'})
        elif u.path == '/api/motion':         # a motion button: greeting, refuse, dance, spin, twirl, stand; speed 0.1..2 (1 = as designed)
            name = str(d.get('name') or '')
            if name not in ('greeting', 'refuse', 'dance', 'spin', 'twirl', 'nod', 'shake', 'stand'):
                return self.send_json({'error': 'unknown motion'}, 400)
            if 'speed' in d:
                try:
                    sp = max(0.1, min(2.0, float(d["speed"])))
                except (TypeError, ValueError):
                    sp = None
                if sp:
                    if BODY is not None:
                        BODY.speed = sp
                    SIM['speed'] = sp
            if BODY is None:
                ok, why = (True, '') if SIM['armed'] else (False, 'not_armed')
                if ok:
                    SIM['playing'], SIM['play_t'] = name, time.time()
            else:
                J.apply('stop', False, True) if J.mode != 'stopped' else None
                ok, why = BODY.play(name)
            J.emit('system', text=f'motion {name}' + ('' if ok else f' refused ({why})') + (' (simulated)' if BODY is None else ''), kind='motion')
            self.send_json({'ok': ok, 'why': why, 'body': body_status()})
        elif u.path == '/api/legs':           # the legs card: relax (limp), hold (lock where they are), stand (go to the saved pose), save (this pose is the stand)
            act = str(d.get('action') or '')
            if act not in ('relax', 'hold', 'stand', 'save'):
                return self.send_json({'error': 'action: relax, hold, stand or save'}, 400)
            if BODY is None:
                ok, why = (False, 'not_armed') if act == 'stand' and not SIM['armed'] else (True, '')
            else:
                if act == 'stand' and J.mode != 'stopped':
                    J.apply('stop', False, True)
                ok, why = {'relax': BODY.relax, 'hold': BODY.hold, 'stand': BODY.go_stand, 'save': BODY.save_stand}[act]()
            J.emit('system', text=f'legs: {act}' + ('' if ok else f' refused ({why})') + (' (simulated)' if BODY is None else ''), kind='motion')
            self.send_json({'ok': ok, 'why': why, 'body': body_status()})
        elif u.path == '/api/cam':            # Take photo
            ok, why = cam_snap()
            self.send_json({'ok': ok, 'why': why})
        elif u.path == '/api/lidar':          # reset the map, set which way is front / left (a box in front of / left of the dog), save / load / recognize a place
            act = str(d.get('action') or '')
            if LIDAR is None:
                return self.send_json({'ok': False, 'why': LIDAR_WHY})
            if act == 'reset':
                ok, why = LIDAR.reset_map()
            elif act in ('front', 'left'):
                ok, why = LIDAR.set_dir(act)
            elif act == 'save':
                ok, why = LIDAR.save(d.get('name') or '')
            elif act in ('load', 'use'):              # use a saved map: find the dog on it
                ok, why = LIDAR.load(d.get('name') or '')
            elif act == 'new':                        # start a new map (saved maps stay in the list)
                ok, why = LIDAR.reset_map()
            elif act == 'rename':
                ok, why = LIDAR.rename(d.get('name') or '', d.get('new') or '')
            elif act == 'delete':
                ok, why = LIDAR.delete(d.get('name') or '')
            elif act == 'label':                      # named spots: op add / rename / move / del, on map (default: the map in use)
                ok, why = LIDAR.label(str(d.get('op') or ''), d.get('map'), d.get('id'), d.get('name'), d.get('x'), d.get('y'))
            elif act == 'recognize':
                threading.Thread(target=LIDAR.recognize, daemon=True).start()
                ok, why = True, ''
            elif act == 'explore':                    # drive around by itself and map, like a robot vacuum (rough)
                if EXPLORE is None:
                    ok, why = False, 'no explorer'
                elif BODY.playing:
                    ok, why = False, 'busy'
                else:
                    if J.mode != 'stopped':
                        J.apply('stop', False, True)
                    try:
                        secs = int(d.get('secs') or 600)
                    except (TypeError, ValueError):
                        secs = 180
                    ok, why = EXPLORE.start(secs)
                    J.emit('system', text='explore ' + ('started' if ok else 'refused (%s)' % why), kind='motion')
            elif act == 'explore_stop':
                if EXPLORE is not None:
                    EXPLORE.stop('stopped from the page')
                ok, why = True, ''
            else:
                return self.send_json({'error': 'action: reset, new, front, left, save, use, rename, delete, label, recognize, explore or explore_stop'}, 400)
            self.send_json({'ok': ok, 'why': why})
        elif u.path == '/api/client':         # test rounds: the page reports what its microphone heard. Goes to the log file only
            items = d.get('items')
            self.send_json({'ok': True, 'n': J.client_note(items if isinstance(items, list) else [])})
        elif u.path == '/api/warm':           # the user started to speak: have the connection to the model open when the words arrive
            threading.Thread(target=API.warm, daemon=True).start()
            self.send_json({'ok': True})
        else:
            self.send_json({'error': 'not found'}, 404)


SIM = {'armed': False, 'speed': 0.3, 'drive': [0, 0, 0], 'drive_t': 0, 'playing': None, 'play_t': 0}     # the control page against the simulated body


def body_status():
    if BODY is not None:
        st = BODY.status()
        st['sim'] = False
        return st
    now = time.time()
    playing = SIM['playing'] if SIM['playing'] and now - SIM['play_t'] < 8 / SIM['speed'] else None
    return {'sim': True, 'why': {'body': BODY_WHY}, 'armed': SIM['armed'], 'speed': SIM['speed'], 'playing': playing,
            'progress': round((now - SIM['play_t']) / (8 / SIM['speed']), 2) if playing else None,
            'drive': SIM['drive'] if now - SIM['drive_t'] < 0.5 else [0, 0, 0], 'servo': False, 'mega': False, 'imu': None,
            'calib_missing': [], 'servos': {}, 'servo_volt': None, 'servos_online': 0, 'servos_holding': 0, 'mega_status': '', 'stand_saved': False}


def start_body():
    global BODY, BODY_WHY
    if os.environ.get('JUNO_BODY') != 'real':
        return
    try:
        import body as body_mod
        BODY = body_mod.Body()
        BODY_WHY = 'real: ' + (', '.join(f'{k}: {v}' for k, v in BODY.why.items()) or 'all parts found')
        if os.environ.get('JUNO_AUTOSTAND', '1') == '1' and BODY.bus is not None and BODY.stand_saved():
            ok, why = BODY.go_stand(boot=True)                # power-on: the legs go slowly to the saved stand pose and hold it
            BODY_WHY += ', standing up' if ok else f', did not stand up ({why})'
    except Exception as e:
        BODY, BODY_WHY = None, 'real body failed: ' + type(e).__name__ + ': ' + str(e)[:120]
    start_lidar()


def start_lidar():
    """the RPLIDAR under the belly: live scan + map for the control page. Display only: the safety layer does not use it yet"""
    global LIDAR, LIDAR_WHY
    if BODY is None:
        return
    if not BODY.ports.get('lidar'):
        LIDAR_WHY = 'no lidar plugged in'
        return
    try:
        import lidar as lidar_mod
        imu = BODY.imu
        if imu is not None:                               # the body's 2 s watcher and the lidar both read the IMU: one at a time
            lk, read = threading.Lock(), imu.read
            def locked_read():
                with lk:
                    return read()
            imu.read = locked_read
        LIDAR = lidar_mod.Lidar(BODY.ports['lidar'], imu=imu)
        LIDAR_WHY = ''
        global EXPLORE
        import explore as explore_mod
        EXPLORE = explore_mod.Explorer(BODY, LIDAR, log=lambda s: J.emit('system', text=s, kind='motion'))
    except Exception as e:
        LIDAR, LIDAR_WHY = None, 'lidar failed: ' + type(e).__name__ + ': ' + str(e)[:120]


def serve(port, tls=False):
    srv = ThreadingHTTPServer(('0.0.0.0', port), H)
    srv.daemon_threads = True
    if tls:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(os.path.join(HERE, 'cert.pem'), os.path.join(HERE, 'key.pem'))
        srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
    srv.serve_forever()


def ear_log(what, text, **kw):
    """what the Pi's ears heard and did not pass on is only written down in test rounds: it may be other people's talk"""
    if DEBUG or what == 'error':
        J.client_note([dict(kw, what='ear', ev=what, text=text)])


def start_ears():
    global EARS, EARS_WHY
    if ears_mod is None:
        return
    engine, EARS_WHY = ears_mod.make_engine()
    if engine is not None:
        EARS = ears_mod.Ears(engine, on_phrase=lambda text, lang: J.hear(text, 'voice'), is_stop=is_stop, log=ear_log)


def main():
    if '--camera-test' in sys.argv:
        sys.exit(camera_test())
    start_ears()
    start_body()
    J.reset()                                           # the front sensor depends on which body is there
    threading.Thread(target=J.worker, daemon=True).start()
    threading.Thread(target=J.ticker, daemon=True).start()
    threading.Thread(target=J.camera_watch, daemon=True).start()
    if os.path.exists(os.path.join(HERE, 'cert.pem')) and os.path.exists(os.path.join(HERE, 'key.pem')):
        threading.Thread(target=serve, args=(PORT + 443, True), daemon=True).start()
        print(f'https on {PORT + 443}', flush=True)
    print(f'Juno brain v0.8 (body: {BODY_WHY}, model {"fake" if FAKE else MODEL}{", test log on" if DEBUG else ""}, ears: {EARS.engine.name if EARS else "none (" + EARS_WHY + ")"}, lidar: {"on" if LIDAR else LIDAR_WHY}) on http port {PORT}', flush=True)
    serve(PORT)


if __name__ == '__main__':
    main()
