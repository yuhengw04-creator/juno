"""Juno: checks the Pi's own ears and voice without a microphone. The Pi says test phrases with its own voice and listens to them:
   voice (text to speech) -> phrase finding -> speech recognition -> the wake-word rules.   Run:  venv/bin/python3 ears_selftest.py
A synthetic voice is not a person: this shows that the parts work together and how fast they are, not how well a real voice is understood."""
import sys, time
import numpy as np
import ears

engine, why = ears.make_engine()
if engine is None:
    sys.exit('no ears: ' + why)
t0 = time.time()
while not getattr(engine, 'loaded', engine.ready) and time.time() - t0 < 120:
    time.sleep(0.2)
so = getattr(engine, 'so', None)
print(f"engine {engine.name} {getattr(so, '__version__', '')}: ready={engine.ready} voices={sorted(getattr(engine, 'voices', None) or [])} loaded in {time.time() - t0:.1f} s {engine.why}")
for lang, w in (getattr(engine, 'voice_why', None) or {}).items():
    print(f'   no {lang} voice: {w}')
if not engine.ready:
    sys.exit(1)
STOPS = ('stop', 'stopit', 'stopnow', 'junostop', 'heyjunostop', 'wait', '停', '停下', '停一下', '等一下', '站住')      # brain.py has the full rule (STOP_RE)
sent, notes = [], []
E = ears.Ears(engine, on_phrase=lambda text, lang: sent.append((text, lang)), is_stop=lambda t: ears.norm(t) in STOPS,
              log=lambda what, text, **kw: notes.append((what, text, kw)))


def to16k(pcm, rate):
    """the voice's sound at the rate the recognizer wants (what 16 kHz cannot hold is taken out first)"""
    x = np.frombuffer(pcm, '<i2').astype(np.float32)/32768.0
    if rate == ears.RATE:
        return x
    if rate > ears.RATE:
        n = np.arange(-48, 49)
        h = np.sinc(n*ears.RATE/rate*0.92)*np.hamming(len(n))
        x = np.convolve(x, h/h.sum(), 'same')
    return np.interp(np.arange(0, len(x), rate/ears.RATE), np.arange(len(x)), x).astype(np.float32)


def listen(x):
    """feeds sound the way the phone page does: pieces of a tenth of a second, then quiet"""
    x = np.concatenate([np.zeros(4800, np.float32), x, np.zeros(int(ears.RATE*1.2), np.float32)])
    pcm = (np.clip(x, -1, 1)*32767).astype('<i2')
    n0, k = len(notes), listen.seq
    for i in range(0, len(pcm), 1600):
        k += 1
        E.feed('selftest', k, pcm[i:i + 1600].tobytes())
    listen.seq = k
    t = time.time()
    while len(notes) == n0 and time.time() - t < 6:
        time.sleep(0.02)
    return time.time() - t


listen.seq = 0
# what should happen:  go = passed on to Juno,  wake = the name alone (Juno answers "Yes?"),  stop,  none = not meant for Juno
TESTS = [('en', 'Hey Juno, what is ahead?', 'go'), ('en', 'Juno, faster please.', 'go'), ('en', 'Hey Juno, where are we?', 'go'), ('en', 'Hey Juno.', 'wake'),
         ('en', 'What a nice day.', 'none'), ('en', 'Go left.', 'none'), ('en', 'Stop.', 'stop'), ('en', 'Juno, stop.', 'stop'), ('en', 'Wait.', 'stop'),
         ('zh', '朱诺，前面是什么？', 'go'), ('zh', '嘿，朱诺，走吧。', 'go'), ('zh', '今天天气不错。', 'none'), ('zh', '停下。', 'stop'), ('zh', '停。', 'stop')]
ok = n = 0
print(f"{'said':26} {'heard':32} {'decision':14} {'passed on':20} {'voice':12} {'wait':6}")
for lang, text, want in TESTS:
    t = time.time()
    r = engine.speak(text, lang) if engine.has_tts else None
    tts = time.time() - t
    if not r:
        print(f"{text:26} (no {lang} voice on the Pi: the phone speaks this language)")
        continue
    x = to16k(*r)
    n0, s0, c0 = len(notes), len(sent), (E.cur.cue if E.cur else 0)
    wait = listen(x)
    heard = notes[-1] if len(notes) > n0 else ('', '(nothing)', {})
    got = sent[-1][0] if len(sent) > s0 else None
    cue = (E.cur.cue if E.cur else 0) > c0
    did = 'wake' if cue else 'none' if got is None else 'stop' if (ears.norm(got) in STOPS) else 'go'
    n += 1
    ok += did == want
    print(f"{text:26} {heard[1][:30]:32} {str(heard[2].get('why', '')):14} {str(got)[:18]:20} {tts:4.2f}s/{len(x)/ears.RATE:3.1f}s   {wait:4.2f}s  {'ok' if did == want else 'DIFFERENT (wanted ' + want + ')'}")
    E.poke('selftest', flush=True)                             # the name alone leaves the ears awake for a few seconds: not into the next test
    time.sleep(3.1 if did == 'stop' else 0.2)                  # a second stop within three seconds counts as the same one
print(f'\n{ok} of {n} as expected.   voice = time to make the sound / its length.   wait = computing time once the sound is in (in real use add the {ears.SILENCE} s pause that ends a phrase).')
print('This is the Pi listening to its own synthetic voice. A real voice through a headset microphone will differ.')
