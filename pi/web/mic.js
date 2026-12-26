// Juno: reads the microphone inside the page and hands it on as 16 kHz, 16-bit sound in pieces of a tenth of a second.
// Runs as an audio worklet (its own thread). The page sends the pieces to the Pi, which does the listening (ears.py).
class JunoMic extends AudioWorkletProcessor {
  constructor(){ super(); this.acc = 0; this.sum = 0; this.cnt = 0; this.last = 0; this.out = new Int16Array(1600); this.n = 0; }
  process(inputs){
    const ch = inputs[0] && inputs[0][0]; if (!ch) return true;
    for (let i = 0; i < ch.length; i++){                    // from the device's rate (48000, 44100, 16000 ...) down to 16000: average the samples in between
      this.sum += ch[i]; this.cnt++; this.acc += 16000;
      while (this.acc >= sampleRate){
        this.acc -= sampleRate; if (this.cnt){ this.last = this.sum/this.cnt; this.sum = 0; this.cnt = 0; }
        const v = Math.max(-1, Math.min(1, this.last)); this.out[this.n++] = v < 0 ? v*32768 : v*32767;
        if (this.n === this.out.length){ const b = this.out.buffer; this.port.postMessage(b, [b]); this.out = new Int16Array(1600); this.n = 0; }
      }
    }
    return true;
  }
}
registerProcessor('juno-mic', JunoMic);
