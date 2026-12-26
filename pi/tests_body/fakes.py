"""Fake STS servo bus and fake Mega on pseudo-terminals, for testing body.py without hardware."""
import os, pty, select, termios, threading, time, tty


def make_pty():
    m, s = pty.openpty()
    tty.setraw(m)
    tty.setraw(s)
    return m, os.ttyname(s), s


class FakeServos:
    def __init__(self, ids=range(1, 11), echo=False):
        self.m, self.path, self._s = make_pty()
        self.pos = {i: 2048 for i in ids}
        self.torque = {i: 0 for i in ids}
        self.goals_log = []          # (time, {id: goal})
        self.echo = echo
        self.buf = b''
        threading.Thread(target=self.run, daemon=True).start()

    def reply(self, sid, err, params):
        body = [sid, len(params) + 2, err] + list(params)
        os.write(self.m, bytes([0xFF, 0xFF] + body + [(~sum(body)) & 0xFF]))

    def run(self):
        while True:
            r, _, _ = select.select([self.m], [], [], 0.2)
            if not r:
                continue
            try:
                self.buf += os.read(self.m, 4096)
            except OSError:
                return
            while True:
                i = self.buf.find(b'\xff\xff')
                if i < 0 or len(self.buf) < i + 4:
                    break
                ln = self.buf[i + 3]
                if len(self.buf) < i + 4 + ln:
                    break
                pkt = self.buf[i:i + 4 + ln]
                self.buf = self.buf[i + 4 + ln:]
                if ((~sum(pkt[2:-1])) & 0xFF) != pkt[-1]:
                    continue
                if self.echo:
                    os.write(self.m, pkt)
                sid, ins, params = pkt[2], pkt[4], pkt[5:-1]
                if ins == 0x83:                          # sync write
                    addr, n = params[0], params[1]
                    rest = params[2:]
                    g = {}
                    for k in range(0, len(rest), n + 1):
                        s = rest[k]
                        data = rest[k + 1:k + 1 + n]
                        if addr == 41 and n == 7 and s in self.pos:
                            p = data[1] | (data[2] << 8)
                            self.pos[s] = p
                            g[s] = p
                    self.goals_log.append((time.time(), g))
                    continue
                if sid not in self.pos:
                    continue
                if ins == 0x01:
                    self.reply(sid, 0, [])
                elif ins == 0x02:
                    addr, n = params[0], params[1]
                    regs = {56: self.pos[sid] & 0xFF, 57: self.pos[sid] >> 8, 62: 52, 63: 31, 40: self.torque[sid]}
                    self.reply(sid, 0, [regs.get(addr + k, 0) for k in range(n)])
                elif ins == 0x03:
                    addr = params[0]
                    if addr == 40:
                        self.torque[sid] = params[1]
                    self.reply(sid, 0, [])


class FakeMega:
    def __init__(self):
        self.m, self.path, self._s = make_pty()
        self.lines = []
        self.buf = b''
        threading.Thread(target=self.run, daemon=True).start()

    def run(self):
        while True:
            r, _, _ = select.select([self.m], [], [], 0.2)
            if not r:
                continue
            try:
                self.buf += os.read(self.m, 4096)
            except OSError:
                return
            while b'\n' in self.buf:
                line, self.buf = self.buf.split(b'\n', 1)
                s = line.decode().strip()
                self.lines.append((time.time(), s))
                if s == 'Q':
                    os.write(self.m, b'Q v6 hold=0 cmd=0,0,0 age=0 wifi=1\r\n')
                elif s.startswith('H'):
                    os.write(self.m, b'HOLD ON\r\n' if s.endswith('1') else b'HOLD OFF\r\n')
