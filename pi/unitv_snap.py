#!/usr/bin/env python3
"""one JPEG from the M5 UnitV or M5StickV (K210, MaixPy) on its USB serial, written to stdout.
The brain uses it as its camera: JUNO_CAMERA_CMD="/home/leo/juno/venv/bin/python /home/leo/juno/unitv_snap.py". About 6-7 s per picture.
The camera sits upside down in the head, so the sensor flips the picture both ways (a 180 degree turn)."""
import base64, glob, sys, time
import serial
CODE = b"""import sensor, ubinascii
sensor.reset()
sensor.set_pixformat(sensor.RGB565)
sensor.set_framesize(sensor.QVGA)
try:
    sensor.set_vflip(1)
    sensor.set_hmirror(1)
except Exception:
    pass
sensor.skip_frames(20)
img = sensor.snapshot()
j = img.compress(quality=80)
try:
    d = j.to_bytes()
except Exception:
    d = bytes(j)
print('B64' + ubinascii.b2a_base64(d).decode().replace(chr(10), '') + 'END')
"""


def main():
    ports = [p for p in glob.glob('/dev/serial/by-id/*') if 'M5Stack' in p or 'Kongou' in p]
    if not ports:
        sys.exit('no UnitV found')
    s = serial.Serial()
    s.port, s.baudrate, s.timeout = ports[0], 115200, 0.5
    s.dtr = s.rts = False   # opening the port must not reset the K210
    s.open()
    time.sleep(0.2)
    t = time.time()
    while time.time() - t < 3 and b'>>>' not in s.read(2000):
        s.write(b'\r\x03')
    s.write(b'\r\x03\x03')
    time.sleep(0.4)
    s.reset_input_buffer()
    s.write(b'\x01')                     # raw REPL
    time.sleep(0.4)
    s.read(300)
    for k in range(0, len(CODE), 32):     # small pieces: the K210 drops bytes when they come too fast
        s.write(CODE[k:k + 32])
        time.sleep(0.02)
    s.write(b'\x04')
    buf, t0 = b'', time.time()
    while time.time() - t0 < 15:
        buf += s.read(4096)
        if b'END' in buf or buf.count(b'\x04') >= 2:
            break
    s.write(b'\x02')
    s.close()
    i, k = buf.find(b'B64'), buf.find(b'END')
    if i < 0 or k < 0:
        sys.exit('no picture: ' + buf[-400:].decode('latin1'))
    sys.stdout.buffer.write(base64.b64decode(buf[i + 3:k]))


if __name__ == '__main__':
    main()
