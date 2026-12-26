"""Juno's ears and voice, on the Pi (v0.6).

The phone page passes on the sound of its microphone (16 kHz, 16-bit, one channel). Here that sound is cut into phrases (voice activity detection),
turned into words (speech recognition) and checked: only a phrase that starts with the dog's name goes on to Juno. A plain "stop" needs no name.
Juno's lines are turned into sound here as well (text to speech), so the phone does not need its own voices.

This is the way open-source voice assistants are built (Home Assistant, sherpa-onnx, LiveKit): raw sound in, and every step under the program's control.
It replaces the phone browser's own speech recognition, which on iPhones goes deaf (WebKit bug 321436).

Engines:  sherpa-onnx with its models (see SherpaEngine) when they are installed;  JUNO_EARS=fake is a stand-in for tests (tones in place of words).
Nothing in here is needed for the rest of brain.py: without an engine the page keeps using the phone's own speech recognition."""
import collections, difflib, glob, io, os, queue, re, threading, time, wave

try:
    import numpy as np
except ImportError:                                        # no numpy: no ears
    np = None

RATE = 16000                                               # what the page sends and the recognizer expects
SILENCE = float(os.environ.get('JUNO_EARS_SILENCE', '0.5'))   # this much quiet ends a phrase (open-source voice agents use about 0.5 s)
VAD_LEVEL = float(os.environ.get('JUNO_EARS_VAD', '0.4'))     # how sure the voice detector must be, 0 to 1. Its usual setting is 0.5; at 0.4 it found every short "stop" on the Pi
AWAKE_S = 7.0                                              # after the name alone, or a tap on Talk: how long the next phrase is taken without the name
PRE = int(0.5*RATE)                                        # sound kept from before the voice detector woke up, so the first sound of a phrase is not lost
MAX_PHRASE = 12                                            # seconds; a longer phrase is cut
CUES = ('Yes?', '请说。')                                   # what the page answers when only the name was said (T.yes in web/index.html)
MODELS = os.environ.get('JUNO_MODELS') or os.path.join(os.path.dirname(os.path.abspath(__file__)), 'models')

# ---- the rules for a heard phrase: those of the phone page (web/index.html), plus the spellings this recognizer has produced on the Pi ----
HEY = re.compile(r"^(?:hey|hi|hello|ok|okay|嘿|喂|嗨|你好|哈喽)(?![a-z])[\s,.!?，。！？、]*", re.I)
# the name the way speech recognizers tend to write it ("Bruno", "Juneau", "Suno", "Ju know"); after a greeting a looser match is safe
NAME = re.compile(r"^(?!gonna\b)(?:juneau|junot|june\s?oh?|ju\s?k?now?|(?:br|dr|tr)?[jgyhsz]?[uo]{1,2}n{1,2}[oa]h?|"
                  r"[朱茱珠猪诸竹主住祝株蛛祖组足九居举中][诺諾洛落罗懦糯]|布鲁诺)"
                  r"(?:['’]s)?(?![a-z])[\s,.!?:;，。！？：；、]*", re.I)
NAME_HEY = re.compile(r"^(?:(?:do\s)?you\s?know|you\s?no|june|junior|gino|geno|dino|judo|hugo|jude|julio)(?![a-z])[\s,.!?:;，。！？：；、]*", re.I)
# "Juno, faster" is often written "You know, faster". After that spelling only the name alone or a plain command is taken: people do start sentences with "you know"
NAME_SOFT = re.compile(r"^(?:do\s)?you\s?(?:know|no)(?![a-z])[\s,.!?:;，。！？：；、]*", re.I)
PLAIN = {'go', 'letsgo', 'goon', 'start', 'faster', 'slower', 'gofaster', 'goslower', 'speedup', 'slowdown', 'left', 'right', 'goleft', 'goright', 'turnleft', 'turnright',
         'turnaround', 'goback', 'straight', 'gostraight', 'keepgoing', 'continue', 'look', 'whatsahead', 'whatisahead', 'whatdoyousee', 'wherearewe', 'whereami', 'stop', 'wait'}
# A stop must not be missed, and a lone short word is the hardest thing for a recognizer. These are ways it has written a lone "stop" or "停".
# Stopping once too often costs little, so this match is loose; it leaves out "don't stop" and "the next stop".
_NOT_STOP = r"(?:don'?t|not|never|no|non|can'?t|cannot|won'?t|didn'?t|doesn'?t|without|a|the|this|that|next|bus|last|first|every|each|one|my|our|your|pit|full|rest|truck)"
_STOP_1 = re.compile(r"^(?:[sdt]?o?t{0,2}o{1,2}[pb]{1,2}){1,2}(?:ped|s)?$")        # one word: stop, top, ttop, dtop, sotop, soop, toptop, sob
_STOP_EN = re.compile(r"^(?:(?!" + _NOT_STOP + r"\s)[a-z']+\s){1,3}stop(?:\s(?:it|now|please|here))?$")
_STOP_ZH = re.compile(r"^(?:[停听挺庭亭厅廷婷]议?(?:下来|一下|下)?|[藤腾疼滕]议?(?:下来|一下|下)|等下|[站遮占战]住)[啊吧了呀]?$")
_PUNCT = re.compile(r"[\s.,!?;:'\"“”‘’，。！？；：、…~\-]+")


def norm(t):
    """for comparing heard words: no case, spaces or punctuation"""
    return _PUNCT.sub('', str(t or '').lower())


def wake_rest(text):
    """what follows the name; '' for the name alone; None when the phrase does not start with the name"""
    t = re.sub(r"^[\s,.!?，。！？、]+", '', str(text or ''))
    hey = HEY.match(t)
    if hey:
        t = t[hey.end():]
    m = NAME.match(t) or (NAME_HEY.match(t) if hey else None)
    if not m:
        m = NAME_SOFT.match(t)
        plain = re.sub(r'^please|please$|now$', '', norm(t[m.end():])) if m else None
        if plain is None or (plain and plain not in PLAIN):
            return None
    return t[m.end():].strip()


def loose_stop(text):
    """'Stop.' or '停。' when the phrase is a stop that the recognizer did not write cleanly, else None"""
    t = str(text or '').lower()
    if _STOP_ZH.match(norm(t)):
        return '停。'
    w = [x for x in (x.strip("'") for x in re.sub(r"[^a-z']+", ' ', t).split()) if x]
    if w and len(w) <= 3 and all(_STOP_1.match(x) for x in w):
        return 'Stop.'
    return 'Stop.' if _STOP_EN.match(' '.join(w)) else None


def to_wav(pcm, rate):
    """16-bit mono samples -> the bytes of a .wav file"""
    b = io.BytesIO()
    with wave.open(b, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(int(rate))
        w.writeframes(pcm)
    return b.getvalue()


# ======================================================================================================================
# engines
# ======================================================================================================================
class EnergyVad:
    """A plain loudness detector. The stand-in engine uses it; the real one uses a trained detector (Silero)."""
    FRAME = 160                                            # 10 ms

    def __init__(self, silence=SILENCE, level=0.02):
        self.silence, self.level = silence, level
        self.rest = np.zeros(0, np.float32)
        self.cur, self.on, self.quiet, self.loud, self.done = [], False, 0, 0, []
        self.tail = collections.deque(maxlen=PRE//self.FRAME)

    def feed(self, x):
        x = np.concatenate([self.rest, x])
        n = len(x)//self.FRAME
        self.rest = x[n*self.FRAME:]
        for i in range(n):
            f = x[i*self.FRAME:(i + 1)*self.FRAME]
            loud = float(np.sqrt(np.mean(f*f))) > self.level
            if not self.on:
                self.loud = self.loud + 1 if loud else 0
                self.tail.append(f)
                if self.loud >= 2:                         # two loud frames in a row: a voice
                    self.on, self.quiet, self.cur = True, 0, list(self.tail)
                    self.tail.clear()
            else:
                self.cur.append(f)
                self.quiet = 0 if loud else self.quiet + 1
                if self.quiet*self.FRAME >= self.silence*RATE or len(self.cur)*self.FRAME >= MAX_PHRASE*RATE:
                    self.flush()

    def speaking(self):
        return self.on

    def flush(self):
        if self.on:
            self.done.append(np.concatenate(self.cur))
        self.cur, self.on, self.quiet, self.loud = [], False, 0, 0

    def pop(self):
        out, self.done = self.done, []
        return out


class FakeEngine:
    """Tests: a tone stands for a phrase (its pitch says which one), and Juno's voice is a tone as long as the line."""
    name = 'fake'
    WORDS = {400: 'Hey Juno', 500: 'Hey Juno, go.', 600: 'Stop.', 700: 'What a nice day.', 800: 'Bruno, what is ahead?', 900: 'Go.', 1000: '嘿，朱诺，走吧。',
             1100: 'Hey Juno, stop.', 1200: 'Turn left.', 1300: 'Juno is ready. Tell me when you want to go.', 1400: 'Yes?', 1500: '停。', 1600: 'Hey Juno, faster.',
             1700: 'Juno, what is that sound', 1800: 'Stop saying that.', 1900: 'Ttop.', 2000: 'To, stop.', 2100: "Don't stop.",
             2200: 'Suno is ready. Tell me when you want to go.'}

    def __init__(self):
        self.ready, self.has_tts, self.loaded, self.why = True, True, True, ''
        self.delay = float(os.environ.get('JUNO_FAKE_ASR', '0'))

    def new_vad(self):
        return EnergyVad()

    def transcribe(self, x):
        if self.delay:
            time.sleep(self.delay)
        if len(x) < 800:
            return '', None
        spec = np.abs(np.fft.rfft(x*np.hanning(len(x))))
        hz = float(np.argmax(spec[1:]) + 1)*RATE/len(x)
        best = min(self.WORDS, key=lambda f: abs(f - hz))
        text = self.WORDS[best] if abs(best - hz) < 40 else ''
        return text, ('zh' if re.search('[一-鿿]', text) else 'en')

    def speak(self, text, lang):
        n = int(RATE*(0.25 + 0.03*len(text)))
        t = np.arange(n)/RATE
        x = 0.2*np.sin(2*np.pi*(330 if lang == 'zh' else 300)*t)
        return (x*32767).astype('<i2').tobytes(), RATE


class SherpaVad:
    """Silero voice activity detection through sherpa-onnx. One per microphone stream."""
    def __init__(self, so, model, silence=SILENCE):
        c = so.VadModelConfig()
        c.silero_vad.model = model
        c.silero_vad.threshold = VAD_LEVEL
        c.silero_vad.min_silence_duration = silence
        c.silero_vad.min_speech_duration = 0.1             # "stop" is a short word
        c.silero_vad.max_speech_duration = MAX_PHRASE
        c.sample_rate = RATE
        self.win = c.silero_vad.window_size
        self.vad = so.VoiceActivityDetector(c, buffer_size_in_seconds=60)
        self.rest = np.zeros(0, np.float32)

    def feed(self, x):
        x = np.concatenate([self.rest, x])
        n = len(x)//self.win
        self.rest = x[n*self.win:]
        for i in range(n):
            self.vad.accept_waveform(x[i*self.win:(i + 1)*self.win])

    def speaking(self):
        return bool(self.vad.is_speech_detected())

    def flush(self):
        self.vad.flush()

    def pop(self):
        out = []
        while not self.vad.empty():
            out.append(np.array(self.vad.front.samples, dtype=np.float32))
            self.vad.pop()
        return out


class SherpaEngine:
    """sherpa-onnx (Apache 2.0). Looks in the models folder for:
         silero_vad.onnx                      voice activity detection
         *sense-voice*/model.int8.onnx        speech recognition (Chinese, English, Japanese, Korean, Cantonese; finds the language itself)
         vits-piper-en*/ , vits-piper-zh*/    Juno's voice, one folder per language (optional: without them the phone's own voice is used)"""
    name = 'sherpa-onnx'

    def __init__(self, root=MODELS, threads=2):
        import sherpa_onnx as so
        self.so, self.root, self.threads = so, root, threads
        self.ready, self.has_tts, self.loaded, self.why = False, False, False, ''    # has_tts: a voice is loaded and makes sound. loaded: loading is over
        self.rec, self.voices, self.voice_why = None, {}, {}
        vad = sorted(glob.glob(os.path.join(root, '**', '*silero_vad*.onnx'), recursive=True))
        asr = [d for d in sorted(glob.glob(os.path.join(root, '*sense*voice*'))) if os.path.isdir(d)]
        self.vad_model = vad[0] if vad else ''
        self.asr_dir = asr[-1] if asr else ''
        if not self.vad_model or not self.asr_dir:
            raise RuntimeError('models missing in ' + root + ': ' + ', '.join(n for n, ok in (('silero_vad.onnx', self.vad_model), ('a sense-voice folder', self.asr_dir)) if not ok))
        self.tts_dirs = {}
        for lang, pat in (('en', 'vits-piper-en*'), ('zh', 'vits-piper-zh*')):
            d = [x for x in sorted(glob.glob(os.path.join(root, pat))) if os.path.isdir(x)]
            if d:
                self.tts_dirs[lang] = d[0]
        threading.Thread(target=self.load, daemon=True).start()       # loading takes a few seconds: the rest of the program does not wait for it

    def load(self):
        try:
            so, d = self.so, self.asr_dir
            model = next(p for p in (os.path.join(d, 'model.int8.onnx'), os.path.join(d, 'model.onnx')) if os.path.exists(p))
            kw = dict(model=model, tokens=os.path.join(d, 'tokens.txt'), num_threads=self.threads, use_itn=True, debug=False)
            try:
                self.rec = so.OfflineRecognizer.from_sense_voice(language='auto', **kw)
            except TypeError:                                  # an older version without the language argument
                self.rec = so.OfflineRecognizer.from_sense_voice(**kw)
            self.transcribe(np.zeros(RATE//2, np.float32))     # the first run is slow: do it now
            self.ready = True
        except Exception as e:                                 # the page then keeps to the phone's own recognition
            self.why = type(e).__name__ + ': ' + str(e)[:200]
        for lang, vd in (self.tts_dirs.items() if self.ready else ()):
            try:                                               # each voice on its own: one that fails does not take the other with it
                self.voices[lang] = self.voice(vd)
                if self.speak('OK.' if lang == 'en' else '好。', lang) is None:
                    raise ValueError('it makes no sound (sherpa-onnx 2 cannot read English for this voice: use sherpa-onnx below 2)')
                self.has_tts = True
            except Exception as e:                             # the phone then speaks this language with its own voice
                self.voices.pop(lang, None)
                self.voice_why[lang] = type(e).__name__ + ': ' + str(e)[:160]
        self.loaded = True

    def voice(self, d):
        so = self.so
        onnx = [p for p in sorted(glob.glob(os.path.join(d, '*.onnx')))]
        data, lex = os.path.join(d, 'espeak-ng-data'), os.path.join(d, 'lexicon.txt')
        fsts = [p for p in (os.path.join(d, n) for n in ('phone.fst', 'date.fst', 'number.fst')) if os.path.exists(p)]
        cfg = so.OfflineTtsConfig(
            model=so.OfflineTtsModelConfig(
                vits=so.OfflineTtsVitsModelConfig(model=onnx[0], lexicon=lex if os.path.exists(lex) else '', data_dir=data if os.path.isdir(data) else '',
                                                  tokens=os.path.join(d, 'tokens.txt')),
                provider='cpu', debug=False, num_threads=self.threads),
            rule_fsts=','.join(fsts), max_num_sentences=2)
        if not cfg.validate():
            raise ValueError('voice files not usable: ' + d)
        return so.OfflineTts(cfg)

    def new_vad(self):
        return SherpaVad(self.so, self.vad_model)

    def transcribe(self, x):
        st = self.rec.create_stream()
        st.accept_waveform(RATE, x)
        self.rec.decode_stream(st)
        r = st.result
        lang = str(getattr(r, 'lang', '') or '')
        return str(r.text or '').strip(), ('zh' if 'zh' in lang or 'yue' in lang else 'en' if 'en' in lang else None)

    def speak(self, text, lang):
        tts = self.voices.get('zh' if lang == 'zh' else 'en')  # no voice for this language: the phone speaks it with its own
        if tts is None:
            return None
        try:
            a = tts.generate(text, sid=0, speed=1.0)
        except TypeError:                                      # newer versions take one settings object
            g = self.so.GenerationConfig()
            g.sid, g.speed = 0, 1.0
            a = tts.generate(text, g)
        x = np.asarray(a.samples, dtype=np.float32)
        if not len(x):
            return None
        return (np.clip(x, -1, 1)*32767).astype('<i2').tobytes(), int(a.sample_rate)


def make_engine():
    """the engine chosen by JUNO_EARS: off | fake | auto (sherpa-onnx if it and its models are there). Returns (engine or None, why not)"""
    want = os.environ.get('JUNO_EARS', 'auto')
    if want == 'off':
        return None, 'switched off (JUNO_EARS=off)'
    if np is None:
        return None, 'numpy is not installed'
    if want == 'fake':
        return FakeEngine(), ''
    try:
        return SherpaEngine(), ''
    except ImportError:
        return None, 'sherpa-onnx is not installed'
    except Exception as e:
        return None, str(e)[:200]


# ======================================================================================================================
# from sound to phrases to Juno
# ======================================================================================================================
class Stream:
    """one open microphone (one phone page)"""
    def __init__(self, sid, vad):
        self.sid, self.vad = sid, vad
        self.seq, self.t = -1, time.time()
        self.buf = np.zeros(0, np.float32)                 # the sound of the phrase being said (for the words shown while it is said)
        self.on, self.t_on, self.play0, self.play_t = False, 0.0, False, 0.0
        self.part, self.part_t, self.part_busy, self.part_n, self.live = '', 0.0, False, 0, True
        self.awake = 0.0                                   # until when a phrase is taken without the name
        self.cue = self.cut = self.sent = 0                # counters the page watches: answer "Yes?", stop talking, a phrase went to Juno
        self.heard = None


class Ears:
    def __init__(self, engine, on_phrase, is_stop, log=None):
        self.engine, self.on_phrase, self.is_stop, self.log = engine, on_phrase, is_stop, log
        self.lock = threading.RLock()
        self.cur, self.gone = None, collections.deque(maxlen=20)       # the open stream; streams that were replaced by a newer one
        self.jobs, self.tq = queue.Queue(), queue.Queue()
        self.stop_t, self.hn = 0.0, 0
        self.lines = collections.deque(maxlen=12)          # what the page was given to say lately: the microphone may hear it back
        self.wavs, self.pend = collections.OrderedDict(), {}
        threading.Thread(target=self.asr_worker, daemon=True).start()
        threading.Thread(target=self.tts_worker, daemon=True).start()

    def info(self):
        e = self.engine
        return {'ok': bool(e.ready), 'tts': bool(e.ready and e.has_tts), 'engine': e.name, 'silence': SILENCE, 'why': e.why,
                'voices': sorted(getattr(e, 'voices', None) or ())}

    # ---------- sound in ----------
    def stream(self, sid):
        s = self.cur
        if s is not None and s.sid == sid:
            return s
        if sid in self.gone:
            return None                                    # a newer page has taken over: this one is told to stop
        if s is not None:
            self.gone.append(s.sid)
        s = self.cur = Stream(sid, self.engine.new_vad())
        return s

    def feed(self, sid, seq, pcm, playing=False):
        """one piece of sound from the page; returns what the page should show"""
        if not self.engine.ready:
            return {'state': 'off', 'why': self.engine.why or 'loading'}
        now = time.time()
        x = np.frombuffer(pcm, dtype='<i2').astype(np.float32)/32768.0
        with self.lock:
            s = self.stream(sid)
            if s is None:
                return {'state': 'off', 'why': 'other'}
            if seq <= s.seq:
                return self.state(s)                       # a piece that came twice or too late
            s.seq, s.t = seq, now
            if playing:
                s.play_t = now
            s.vad.feed(x)
            if s.vad.speaking() and not s.on:              # a phrase begins
                s.on, s.t_on, s.play0 = True, now, now - s.play_t < 0.4
                s.part, s.part_t, s.part_n, s.live = '', now, 0, True
            s.buf = np.concatenate([s.buf, x])
            if not s.on and len(s.buf) > PRE:
                s.buf = s.buf[-PRE:]
            segs = s.vad.pop()
            for seg in segs:                               # a phrase ended
                audio = self.whole(s, seg, max(0.0, SILENCE - 0.2)) if s.on else seg
                self.jobs.put(('final', s, audio, s.play0 if s.on else now - s.play_t < len(seg)/RATE + 0.4))
                s.on, s.buf = False, s.buf[-PRE:]
            if s.on and not segs and s.live and not s.part_busy and now - s.part_t > 0.3 and len(s.buf) < 6*RATE and self.jobs.empty():
                s.part_busy, s.part_t = True, now          # words while the phrase is still being said
                self.jobs.put(('partial', s, s.buf.copy(), s.play0))
            return self.state(s)

    def poke(self, sid, awake=False, flush=False, said=''):
        """the Talk button: awake = take the next phrase without the name; flush = the phrase is finished, do not wait for the pause.
        said = words the page is speaking right now from its own store (so they are known if the microphone hears them back)"""
        with self.lock:
            s = self.cur
            if s is None or s.sid != sid:
                return {'state': 'off', 'why': 'other' if sid in self.gone else 'no stream'}
            if said and norm(said):
                self.lines.append((norm(said), time.time()))
            if flush:
                if s.on:
                    s.vad.flush()
                    for k, seg in enumerate(s.vad.pop()):
                        self.jobs.put(('final', s, seg if k else self.whole(s, seg, 0.0), s.play0))
                    s.on, s.buf = False, s.buf[-PRE:]
                else:
                    s.awake = 0.0
            elif awake:
                self.wake(s)
            return self.state(s)

    def whole(self, s, seg, tail):
        """the sound of a phrase that just ended. The detector's own piece (seg) starts late: it wakes up a moment into the first word, and a short word
        like "stop" then loses its first sound. Our copy starts half a second before that. tail = the quiet at its end to leave off, in seconds"""
        n = len(s.buf) - int(tail*RATE)
        return s.buf[:n].copy() if n > len(seg) else seg

    def state(self, s):
        now = time.time()
        return {'state': 'awake' if now < s.awake else 'hearing' if s.on else 'idle', 'partial': s.part if s.on else '', 'cue': s.cue, 'cut': s.cut,
                'sent': s.sent, 'heard': s.heard}

    def asr_worker(self):
        while True:
            kind, s, audio, play0 = self.jobs.get()
            try:
                text, lang = self.engine.transcribe(audio)
            except Exception as e:
                text, lang = '', None
                self.note('error', type(e).__name__ + ': ' + str(e)[:160])
            try:
                if kind == 'partial':
                    self.partial(s, text)
                else:
                    self.phrase(s, text, lang, play0, len(audio)/RATE)
            except Exception as e:
                self.note('error', type(e).__name__ + ': ' + str(e)[:160])

    def partial(self, s, text):
        """words of a phrase still being said: shown on the page only when they are meant for Juno"""
        with self.lock:
            s.part_busy = False
            if not s.on:
                return
            s.part_n += 1
            rest = wake_rest(text)
            mine = time.time() < s.awake or self.is_stop(text) or rest is not None or bool(loose_stop(text))
            s.part = (text if rest is None else rest or text) if mine else ''
            if not mine and time.time() - s.t_on > 1.5:
                s.live = False                             # someone else's talk: no more looking until the phrase ends

    def echo(self, n):
        """are these Juno's own words, heard back through the microphone?"""
        now = time.time()
        for ln, t in self.lines:
            if now - t >= 15:
                continue
            if n == ln or (len(n) >= 6 and (n in ln or ln in n)):
                return True
            if len(n) >= 8:                                # the recognizer may get a word of her line wrong ("Suno is ready"): most of it, in the same order, is enough
                if sum(b.size for b in difflib.SequenceMatcher(None, n, ln, autojunk=False).get_matching_blocks()) >= 0.8*len(n):
                    return True
        return False

    def phrase(self, s, text, lang, play0, secs):
        text = re.sub(r'\s+', ' ', str(text or '')).strip()
        n, now = norm(text), time.time()
        with self.lock:
            s.part = ''
            awake = now < s.awake
            if not n:
                return
            clean = bool(self.is_stop(text))               # a stop needs no name, and a cleanly heard one is never taken for an echo
            loose = None if clean or (play0 and self.echo(n)) else loose_stop(text)      # "Ttop.", "To, stop.", "听。"
            if clean or loose:
                dup = now - self.stop_t < 3.0
                self.hear(s, text, not dup, ('stop again' if dup else 'stop') + (' (loose)' if loose else ''), secs)
                if dup:
                    return
                self.stop_t, s.awake = now, 0.0
                s.cut += 1
                text = loose or text
            else:
                echoed = play0 and self.echo(n)            # the page was speaking when this began, and these are its words
                rest = wake_rest(text)
                if echoed:
                    self.hear(s, text, False, 'page speaking', secs)
                    if awake:
                        s.awake = max(s.awake, now + 3)    # her own "Yes?" came back: keep waiting for the user
                    return
                if rest is None:
                    if not awake:
                        return self.hear(s, text, False, 'no name', secs)
                    self.hear(s, text, True, 'awake', secs)
                elif norm(rest):
                    self.hear(s, text, True, 'name', secs)
                    text = rest
                else:                                      # only the name: Juno answers "Yes?" and takes the next phrase as the request
                    self.hear(s, text, True, 'name only', secs)
                    return self.wake(s)
                s.awake = 0.0
                if play0:
                    s.cut += 1                             # the user talks over Juno: she stops talking
            s.sent += 1
        self.on_phrase(text, lang)

    def wake(self, s):
        now = time.time()
        s.awake = now + AWAKE_S
        s.cue += 1
        for c in CUES:                                     # the page now says "Yes?": known, in case the microphone hears it back
            self.lines.append((norm(c), now))

    def hear(self, s, text, used, why, secs=0):
        self.hn += 1
        s.heard = {'n': self.hn, 'text': text[:80], 'used': used, 'why': why}
        self.note('heard', text[:160], used=used, why=why, secs=round(secs, 2))

    def note(self, what, text, **kw):
        if self.log:
            try:
                self.log(what, text, **kw)
            except Exception:
                pass

    # ---------- voice out ----------
    def prepare(self, key, text, lang):
        """start making the sound of a line (does not wait for it)"""
        if not (self.engine.ready and self.engine.has_tts):
            return False
        with self.lock:
            self.lines.append((norm(text), time.time()))
            if key in self.wavs or key in self.pend:
                return True
            self.pend[key] = threading.Event()
        self.tq.put((key, str(text)[:400], 'zh' if lang == 'zh' else 'en'))
        return True

    def voice(self, key, wait=6.0):
        """the sound of a line as a .wav file, or None"""
        with self.lock:
            ev = self.pend.get(key)
        if ev is not None:
            ev.wait(wait)
        with self.lock:
            b = self.wavs.get(key)
            if b is not None:
                self.wavs.move_to_end(key)
            return b

    def tts(self, text, lang, wait=6.0):
        key = ('t', 'zh' if lang == 'zh' else 'en', str(text)[:400])
        return self.voice(key, wait) if self.prepare(key, text, lang) else None

    def tts_worker(self):
        while True:
            key, text, lang = self.tq.get()
            out = None
            try:
                r = self.engine.speak(text, lang)
                if r:
                    out = to_wav(r[0], r[1])
            except Exception as e:
                self.note('error', 'voice: ' + type(e).__name__ + ': ' + str(e)[:160])
            with self.lock:
                if out:
                    self.wavs[key] = out
                    while len(self.wavs) > 160:
                        self.wavs.popitem(last=False)
                ev = self.pend.pop(key, None)
            if ev is not None:
                ev.set()
