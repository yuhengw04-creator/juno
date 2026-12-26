/*
  Juno body v6.2: wheel remote + USB commands from the Raspberry Pi + motor test  (OSOYOO Mega2560 + Model Y motor driver + UART WiFi shield)
  v6.1 added the motor test: each wheel can be tested on its own, without the Pi.
    Phone: join the car's WiFi and open http://192.168.4.1/t
    Computer: plug the Mega in by USB, open Juno_motor_test.html in Chrome or Edge, click "Connect USB" (no WiFi needed)
    Serial command: T wheels power ms      e.g. T 1 120 1000 = left front forward for 1 s
              wheels: 1 left front, 2 right front, 4 left rear, 8 right rear; add them up (15 = all four)
              power: -255..255, negative = backward; ms: 50..5000, stops by itself; X = stop now
    Lift the dog before testing, all four wheels off the ground.

  v6 vs v5: the servos are no longer driven by the Mega (the Pi drives the URT-2 servo board directly over USB), so the servo code is gone;
                   added the H command: when the Pi sees something ahead it blocks "forward"; the phone remote can still reverse, strafe and turn.

  Phone: join the car's WiFi and open http://192.168.4.1 in the browser
    Left stick: drive in the direction you push; further = faster
    Right stick: turn left / right
    Both together: drive while turning
    Let go: stops at once. If the phone disconnects or leaves the browser, the car stops by itself within 0.8 s

  USB serial commands (used by the Pi; can also be tried from a serial monitor), 115200 baud, one per line:
    D vx vy w   drive (-100..100, same as the remote: vy forward, vx right, w turn right; stops after 0.8 s without a new command)
    H 1         block forward: the forward part of every drive command is dropped (phone and D commands alike).
                Send H 1 again within 0.5 s to keep blocking, otherwise it releases (so the remote still works if the Pi crashes or is unplugged)
    H 0         release now
    X           stop now (all wheels)
    Q           report the current state
  Note: opening this serial port from the Pi resets the Mega (the WiFi takes a few seconds to come back), so keep the port open instead of reopening it.

  Library: WiFiEsp (Arduino IDE → Tools → Manage Libraries → search WiFiEsp, by bportaluri)
  Board: Arduino Mega or Mega 2560

  Wiring follows the OSOYOO mecanum car (Mega2560 version), lessons 1 and 6; pin assignments are taken from the OSOYOO lesson code:
    Motors: right front → Model Y board B K1, left front → B K3, right rear → A K1, left rear → A K3
    Model Y: board A IN1..IN4 → D5 D6 D7 D8, ENA ENB → D11 D12
             board B IN1..IN4 → D22 D24 D26 D28, ENA ENB → D9 D10
    WiFi shield: E_RX → D18 (TX1), E_TX → D19 (RX1)
    No wires between the Mega and the URT-2 servo board.
*/
#include <WiFiEsp.h>
#include <EEPROM.h>
#include "page.h"   // remote-control page for the phone (pre-compressed, no need to edit)
#include "page_test.h"   // motor test page (v6.1)

// ================= settings you can change =================
const char AP_SSID[] = "Juno-wheels"; // name of the car's WiFi
const char AP_PASS[] = "juno1234";    // password, at least 8 characters; "" for no password
const uint8_t AP_CHANNEL = 6;
const uint16_t DEADMAN_MS = 800;      // stop the car if no command arrives for this long
const uint8_t TEST_PWM = 150;         // wheel power for the "test" button on the settings page (0..255)
const uint8_t RAMP_STEP = 12;         // soft start: at most this much more every 10 ms (255 = no limit)
// ============================================

// Motor pins (same as the OSOYOO code). Forward = IN1 low, IN2 high.
// Direction was flipped twice: v2 used IN1 high / IN2 low, which drove every direction backwards on the real car, so v4.1 flipped it back
struct Motor { uint8_t pwm, in1, in2; };
const Motor MOT[4] = {
  {10, 26, 28},   // 0 left front: board B ENB / IN3 / IN4 (K3)
  { 9, 22, 24},   // 1 right front: board B ENA / IN1 / IN2 (K1)
  {12,  7,  8},   // 2 left rear: board A ENB / IN3 / IN4 (K3)
  {11,  5,  6},   // 3 right rear: board A ENA / IN1 / IN2 (K1)
};
const uint8_t LED = 13;

// Settings (kept in EEPROM): which wheels are reversed, start power (0..200, default 50)
struct Cfg { uint8_t magic, inv, minPwm, spare; };
Cfg cfg;
const uint8_t CFG_MAGIC = 0xA8;   // changed in v4.1 so old "reverse" settings are cleared and do not stack with the flip

WiFiEspServer server(80);
bool espOk = false;
int16_t cur[4] = {0, 0, 0, 0};   // current output (signed, -255..255)
int16_t tgt[4] = {0, 0, 0, 0};   // target output
uint8_t outInv = 0;              // reverse setting in use (during a test: the page's unsaved one)
uint32_t lastCmd = 0, lastRamp = 0, testEnd = 0, lastBlink = 0;
bool testing = false, ledOn = false;

// ---------------- motors ----------------
void motorOut(uint8_t i, int16_t v) {
  if (outInv & (1 << i)) v = -v;
  const Motor &m = MOT[i];
  // forward = IN1 low, IN2 high (v4.1: flipped back after v2..v4 drove backwards)
  if (v > 0)      { digitalWrite(m.in1, LOW);  digitalWrite(m.in2, HIGH); analogWrite(m.pwm, v); }
  else if (v < 0) { digitalWrite(m.in1, HIGH); digitalWrite(m.in2, LOW);  analogWrite(m.pwm, -v); }
  else            { digitalWrite(m.in1, LOW);  digitalWrite(m.in2, LOW);  analogWrite(m.pwm, 0); }
}

void stopNow() {
  for (uint8_t i = 0; i < 4; i++) { tgt[i] = 0; cur[i] = 0; motorOut(i, 0); }
}

// ---------------- motor test (v6.1) ----------------
// mask: 1 left front, 2 right front, 4 left rear, 8 right rear (add up); p: -255..255, positive = forward; ms: how long, stops by itself.
// Power goes straight to the chosen wheels, the others stop: no soft start, and the Pi's forward block is ignored.
// The reverse settings still apply, so "forward" matches the remote. The remote and D commands are ignored during a test.
long clampL(long v, long lo, long hi) { return v < lo ? lo : (v > hi ? hi : v); }

void testStop() {
  testing = false; outInv = cfg.inv;
  stopNow();
  lastCmd = millis() - DEADMAN_MS - 1;   // wait for a new remote command before moving
}

void motorTest(uint8_t mask, int16_t p, uint16_t ms) {
  if (p > 255) p = 255;
  if (p < -255) p = -255;
  if (ms < 50) ms = 50;
  if (ms > 5000) ms = 5000;
  mask &= 15;
  if (!mask || p == 0) { testStop(); return; }
  outInv = cfg.inv;
  for (uint8_t i = 0; i < 4; i++) {
    int16_t v = (mask & (1 << i)) ? p : 0;
    tgt[i] = v; cur[i] = v; motorOut(i, v);
  }
  testing = true; testEnd = millis() + ms;
}

int16_t toPwm(int16_t s) {           // -100..100 → signed PWM; tiny values count as 0
  int16_t a = s < 0 ? -s : s;
  if (a < 3) return 0;
  if (a > 100) a = 100;
  int16_t p = cfg.minPwm + (int32_t)(a - 3) * (255 - cfg.minPwm) / 97;
  return s > 0 ? p : -p;
}

// Mecanum mixing: vy forward, vx right, w turn right (all -100..100)
void drive(int8_t vx, int8_t vy, int8_t w) {
  int16_t s[4];
  s[0] = (int16_t)vy + vx + w;   // left front
  s[1] = (int16_t)vy - vx - w;   // right front
  s[2] = (int16_t)vy - vx + w;   // left rear
  s[3] = (int16_t)vy + vx - w;   // right rear
  int16_t m = 100;
  for (uint8_t i = 0; i < 4; i++) { int16_t a = s[i] < 0 ? -s[i] : s[i]; if (a > m) m = a; }
  for (uint8_t i = 0; i < 4; i++) tgt[i] = toPwm((int32_t)s[i] * 100 / m);
}

// ---------------- forward block (the Pi's H command) ----------------
const uint16_t HOLD_MS = 500;        // H 1 lasts this long; the Pi must resend before then to keep blocking
bool hold = false;
uint32_t holdUntil = 0;
int8_t lastVx = 0, lastVy = 0, lastW = 0;   // latest command (phone or Pi)

void applyDrive() {                  // drive by the latest command; drop the forward part while blocked
  int8_t vy = (hold && lastVy > 0) ? 0 : lastVy;
  drive(lastVx, vy, lastW);
}

void onDrive(int8_t vx, int8_t vy, int8_t w) {
  lastCmd = millis();
  lastVx = vx; lastVy = vy; lastW = w;
  if (testing) return;               // ignore the sticks while testing a wheel
  applyDrive();
}

void setHold(bool on) {
  if (on) holdUntil = millis() + HOLD_MS;
  if (on == hold) return;
  hold = on;
  Serial.println(on ? F("HOLD ON") : F("HOLD OFF"));
  if (!testing && millis() - lastCmd <= DEADMAN_MS) applyDrive();   // recompute at once with the new rule
}

// every 10 ms: slowing down, stopping and reversing happen at once; speeding up follows RAMP_STEP
void rampStep() {
  for (uint8_t i = 0; i < 4; i++) {
    int16_t c = cur[i], t = tgt[i];
    if (t == 0 || (c > 0 && t < 0) || (c < 0 && t > 0)) c = 0;
    if (t != 0) {
      int16_t at = t < 0 ? -t : t, ac = c < 0 ? -c : c;
      if (c == 0) { int16_t st = cfg.minPwm > RAMP_STEP ? cfg.minPwm : RAMP_STEP; if (st > at) st = at; c = t > 0 ? st : -st; }
      else if (at <= ac) c = t;
      else { int16_t step = at - ac < RAMP_STEP ? at - ac : RAMP_STEP; c += t > 0 ? step : -step; }
    }
    if (c != cur[i]) { cur[i] = c; motorOut(i, c); }
  }
}

// ---------------- settings ----------------
void loadCfg() {
  EEPROM.get(0, cfg);
  if (cfg.magic != CFG_MAGIC || cfg.minPwm > 200 || cfg.inv > 15) {
    cfg.magic = CFG_MAGIC; cfg.inv = 0; cfg.minPwm = 50; cfg.spare = 0;
  }
}
void saveCfg() { EEPROM.put(0, cfg); }

// ---------------- SHA-1 and base64 for the WebSocket handshake ----------------
static uint32_t rol(uint32_t x, uint8_t n) { return (x << n) | (x >> (32 - n)); }
void sha1(const uint8_t *msg, uint16_t len, uint8_t out[20]) {
  uint32_t h[5] = {0x67452301UL, 0xEFCDAB89UL, 0x98BADCFEUL, 0x10325476UL, 0xC3D2E1F0UL};
  uint8_t blk[64]; uint32_t w[16];
  for (uint32_t off = 0;; off += 64) {
    for (uint8_t j = 0; j < 64; j++) {
      uint32_t k = off + j;
      blk[j] = k < len ? msg[k] : (k == len ? 0x80 : 0);
    }
    bool last = (uint32_t)len + 9 <= off + 64;
    if (last) { uint32_t bits = (uint32_t)len * 8; for (uint8_t j = 0; j < 4; j++) blk[63 - j] = bits >> (8 * j); }
    for (uint8_t t = 0; t < 16; t++)
      w[t] = ((uint32_t)blk[4 * t] << 24) | ((uint32_t)blk[4 * t + 1] << 16) | ((uint32_t)blk[4 * t + 2] << 8) | blk[4 * t + 3];
    uint32_t a = h[0], b = h[1], c = h[2], d = h[3], e = h[4];
    for (uint8_t t = 0; t < 80; t++) {
      if (t >= 16) w[t & 15] = rol(w[(t + 13) & 15] ^ w[(t + 8) & 15] ^ w[(t + 2) & 15] ^ w[t & 15], 1);
      uint32_t f, k;
      if (t < 20)      { f = (b & c) | (~b & d);          k = 0x5A827999UL; }
      else if (t < 40) { f = b ^ c ^ d;                   k = 0x6ED9EBA1UL; }
      else if (t < 60) { f = (b & c) | (b & d) | (c & d); k = 0x8F1BBCDCUL; }
      else             { f = b ^ c ^ d;                   k = 0xCA62C1D6UL; }
      uint32_t tmp = rol(a, 5) + f + e + k + w[t & 15];
      e = d; d = c; c = rol(b, 30); b = a; a = tmp;
    }
    h[0] += a; h[1] += b; h[2] += c; h[3] += d; h[4] += e;
    if (last) break;
  }
  for (uint8_t i = 0; i < 20; i++) out[i] = h[i >> 2] >> (24 - 8 * (i & 3));
}
void base64(const uint8_t *in, uint8_t len, char *out) {
  static const char T[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
  uint8_t o = 0;
  for (uint8_t i = 0; i < len; i += 3) {
    uint32_t v = (uint32_t)in[i] << 16 | (i + 1 < len ? (uint32_t)in[i + 1] << 8 : 0) | (i + 2 < len ? in[i + 2] : 0);
    out[o++] = T[(v >> 18) & 63]; out[o++] = T[(v >> 12) & 63];
    out[o++] = i + 1 < len ? T[(v >> 6) & 63] : '=';
    out[o++] = i + 2 < len ? T[v & 63] : '=';
  }
  out[o] = 0;
}

// ---------------- HTTP ----------------
char obuf[512];   // reply buffer (the page is also sent from here in chunks)

void sendBuf(WiFiEspClient &c, uint16_t n) { if (n) c.write((const uint8_t *)obuf, n); }

// send a short reply: status line + type + body (all in RAM), then close
void reply(WiFiEspClient &c, const char *status, const char *type, const char *body) {
  uint16_t bl = strlen(body);
  snprintf(obuf, sizeof obuf, "HTTP/1.1 %s\r\nContent-Type: %s\r\nContent-Length: %u\r\nCache-Control: no-store\r\nConnection: close\r\n\r\n%s",
           status, type, (unsigned)bl, body);
  sendBuf(c, strlen(obuf));
  c.stop();
}

void sendPage(WiFiEspClient &c, bool notModified, const uint8_t *gz, uint16_t gzLen, const char *etag) {
  if (notModified) {
    snprintf(obuf, sizeof obuf, "HTTP/1.1 304 Not Modified\r\nETag: \"%s\"\r\nCache-Control: no-cache\r\nConnection: close\r\n\r\n", etag);
    sendBuf(c, strlen(obuf)); c.stop(); return;
  }
  snprintf(obuf, sizeof obuf, "HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\nContent-Encoding: gzip\r\nContent-Length: %u\r\n"
           "ETag: \"%s\"\r\nCache-Control: no-cache\r\nConnection: close\r\n\r\n", (unsigned)gzLen, etag);
  sendBuf(c, strlen(obuf));
  for (uint16_t off = 0; off < gzLen; off += sizeof obuf) {
    uint16_t left = gzLen - off, n = left < sizeof obuf ? left : sizeof obuf;
    memcpy_P(obuf, gz + off, n);
    sendBuf(c, n);
  }
  c.stop();
}

// find a number in parameters like "a=1&b=2"
bool argInt(const char *q, const char *name, long *v) {
  uint8_t nl = strlen(name);
  for (const char *p = q; p && *p; ) {
    if (!strncmp(p, name, nl) && p[nl] == '=') { *v = atol(p + nl + 1); return true; }
    p = strchr(p, '&'); if (p) p++;
  }
  return false;
}

bool startsI(const char *s, const char *pre) {
  for (; *pre; s++, pre++) if (tolower(*s) != tolower(*pre)) return false;
  return true;
}

void sendCfg(WiFiEspClient &c) {
  char b[64];
  snprintf(b, sizeof b, "{\"inv\":%u,\"min\":%u,\"v\":\"6.1\"}", cfg.inv, cfg.minPwm);
  reply(c, "200 OK", "application/json", b);
}

void http(WiFiEspClient &c) {
  char line[100], path[48] = "", key[32] = "";
  uint8_t n = 0; bool first = true, upgrade = false, etagHit = false, etagHitT = false;
  while (c.available()) {
    int ch = c.read();
    if (ch < 0) break;
    if (ch == '\r') continue;
    if (ch != '\n') { if (n < sizeof line - 1) line[n++] = ch; continue; }
    line[n] = 0;
    if (first) {                                           // GET /path HTTP/1.1
      char *p = strchr(line, ' ');
      if (p) { char *q = strchr(p + 1, ' '); if (q) *q = 0; strncpy(path, p + 1, sizeof path - 1); path[sizeof path - 1] = 0; }
      first = false;
    } else if (startsI(line, "upgrade:")) {
      for (char *p = line; *p; p++) *p = tolower(*p);
      if (strstr(line, "websocket")) upgrade = true;
    } else if (startsI(line, "sec-websocket-key:")) {
      char *p = line + 18; while (*p == ' ') p++;
      strncpy(key, p, sizeof key - 1); key[sizeof key - 1] = 0;
      for (char *e = key + strlen(key); e > key && e[-1] == ' '; ) *--e = 0;
    } else if (startsI(line, "if-none-match:")) {
      if (strstr(line, PAGE_ETAG)) etagHit = true;
      if (strstr(line, TPAGE_ETAG)) etagHitT = true;
    }
    n = 0;
  }
  if (first) { c.stop(); return; }

  char *q = strchr(path, '?');
  if (q) *q++ = 0; else q = path + strlen(path);
  long a, b;

  if (!strcmp(path, "/ws") && upgrade && key[0]) {       // WebSocket for the remote, stays open
    char buf[72]; uint8_t dig[20]; char acc[32];
    snprintf(buf, sizeof buf, "%s258EAFA5-E914-47DA-95CA-C5AB0DC85B11", key);
    sha1((const uint8_t *)buf, strlen(buf), dig);
    base64(dig, 20, acc);
    snprintf(obuf, sizeof obuf, "HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: %s\r\n\r\n", acc);
    sendBuf(c, strlen(obuf));
    lastCmd = millis();
    Serial.println(F("phone connected"));
  } else if (!strcmp(path, "/") || !strcmp(path, "/index.html")) {
    sendPage(c, etagHit, PAGE_GZ, PAGE_GZ_LEN, PAGE_ETAG);
  } else if (!strcmp(path, "/t")) {                      // motor test page (v6.1)
    sendPage(c, etagHitT, TPAGE_GZ, TPAGE_GZ_LEN, TPAGE_ETAG);
  } else if (!strcmp(path, "/m")) {                      // motor test fallback request (when the WebSocket fails): /m?m=wheels&p=power&t=ms
    long wm = 0, wp = 0, wt = 1000;
    argInt(q, "m", &wm); argInt(q, "p", &wp); argInt(q, "t", &wt);
    motorTest((uint8_t)(wm & 15), (int16_t)clampL(wp, -255, 255), (uint16_t)clampL(wt, 0, 5000));
    reply(c, "200 OK", "text/plain", "ok");
  } else if (!strcmp(path, "/x")) {                      // stop now
    lastVx = lastVy = lastW = 0;
    testStop();
    reply(c, "200 OK", "text/plain", "ok");
  } else if (!strcmp(path, "/c")) {                      // fallback: plain request when the WebSocket fails
    long v[3] = {0, 0, 0}; char *p = q;
    if (!strncmp(p, "v=", 2)) {
      p += 2;
      for (uint8_t i = 0; i < 3 && *p; i++) { v[i] = atol(p); p = strchr(p, ','); if (!p) break; p++; }
    }
    for (uint8_t i = 0; i < 3; i++) { if (v[i] > 100) v[i] = 100; if (v[i] < -100) v[i] = -100; }
    onDrive((int8_t)v[0], (int8_t)v[1], (int8_t)v[2]);
    reply(c, "200 OK", "text/plain", "ok");
  } else if (!strcmp(path, "/cfg")) {
    sendCfg(c);
  } else if (!strcmp(path, "/set")) {
    if (argInt(q, "inv", &a) && a >= 0 && a <= 15) cfg.inv = a;
    if (argInt(q, "min", &b) && b >= 0 && b <= 200) cfg.minPwm = b;    // 0 = can drive very slowly
    saveCfg(); outInv = cfg.inv;
    sendCfg(c);
  } else if (!strcmp(path, "/test")) {                   // settings page: one wheel forward for 1 s
    if (argInt(q, "w", &a) && a >= 0 && a <= 3) {
      stopNow();
      outInv = (argInt(q, "inv", &b) && b >= 0 && b <= 15) ? b : cfg.inv;
      tgt[a] = TEST_PWM; cur[a] = TEST_PWM; motorOut(a, TEST_PWM);
      testing = true; testEnd = millis() + 1000;
    }
    reply(c, "200 OK", "text/plain", "ok");
  } else {
    reply(c, "404 Not Found", "text/plain", "not found");
  }
}

// ---------------- WebSocket data: 3 numbers per frame (vx, vy, w) ----------------
uint8_t wbuf[40]; uint8_t wlen = 0;

void wsData(WiFiEspClient &c) {
  while (c.available()) {
    int ch = c.read();
    if (ch < 0) break;
    if (wlen < sizeof wbuf) wbuf[wlen++] = ch; else wlen = 0;
    while (wlen >= 2) {
      uint8_t op = wbuf[0] & 0x0F, L = wbuf[1] & 0x7F;
      bool masked = wbuf[1] & 0x80;
      if ((wbuf[0] & 0x70) || L > 125) { wlen = 0; break; }   // not our frame, drop it
      uint8_t need = 2 + (masked ? 4 : 0) + L;
      if (need > sizeof wbuf) { wlen = 0; break; }
      if (wlen < need) break;                                 // frame not complete yet
      uint8_t *mk = wbuf + 2, *pl = wbuf + 2 + (masked ? 4 : 0);
      if (masked) for (uint8_t i = 0; i < L; i++) pl[i] ^= mk[i & 3];
      if (op == 0x2 && L == 5 && pl[0] == 'T') {              // motor test (v6.1): 'T', wheels, power, 1 = backward, ms / 20
        int16_t wp = pl[2];
        if (pl[3]) wp = -wp;
        motorTest(pl[1] & 15, wp, (uint16_t)pl[4] * 20);
      } else if (op == 0x2 && L >= 3) {
        onDrive((int8_t)pl[0], (int8_t)pl[1], (int8_t)pl[2]);
      } else if (op == 0x8) {                                 // the phone closed the page
        if (!testing) { for (uint8_t i = 0; i < 4; i++) tgt[i] = 0; }
        wlen = 0; c.stop(); return;
      }
      memmove(wbuf, wbuf + need, wlen - need); wlen -= need;
    }
  }
}

// ---------------- USB serial commands (Pi / serial monitor) ----------------
char cmdBuf[40]; uint8_t cmdLen = 0;

long clamp100(long v) { return v > 100 ? 100 : (v < -100 ? -100 : v); }

void runCmd(char *s) {
  for (char *p = s; *p; p++) *p = toupper(*p);
  while (*s == ' ') s++;
  long a = 0, b = 0, c = 0;
  if (!*s) return;
  if (s[0] == 'D' && sscanf(s + 1, "%ld %ld %ld", &a, &b, &c) == 3) {
    onDrive((int8_t)clamp100(a), (int8_t)clamp100(b), (int8_t)clamp100(c));
  } else if (s[0] == 'H' && sscanf(s + 1, "%ld", &a) == 1) {
    setHold(a != 0);
  } else if (s[0] == 'T' && sscanf(s + 1, "%ld %ld %ld", &a, &b, &c) == 3) {   // motor test (v6.1)
    motorTest((uint8_t)(a & 15), (int16_t)clampL(b, -255, 255), (uint16_t)clampL(c, 0, 5000));
    Serial.println(F("OK T"));
  } else if (!strcmp(s, "X")) {
    lastVx = lastVy = lastW = 0;
    testing = false; outInv = cfg.inv;   // also ends a running motor test
    stopNow();
    lastCmd = millis() - DEADMAN_MS - 1;   // wait for a new command before moving
    Serial.println(F("OK X"));
  } else if (!strcmp(s, "Q")) {
    char b2[80];
    snprintf(b2, sizeof b2, "Q v6.2 hold=%d cmd=%d,%d,%d age=%lu wifi=%d test=%d",
             hold ? 1 : 0, lastVx, lastVy, lastW, (unsigned long)(millis() - lastCmd), espOk ? 1 : 0, testing ? 1 : 0);
    Serial.println(b2);
  } else {
    Serial.println(F("ERR"));
  }
}

void cmdTick() {
  while (Serial.available()) {
    char ch = Serial.read();
    if (ch == '\r' || ch == '\n') { if (cmdLen) { cmdBuf[cmdLen] = 0; cmdLen = 0; runCmd(cmdBuf); } continue; }
    if (cmdLen < sizeof cmdBuf - 1) cmdBuf[cmdLen++] = ch;
  }
}

// ---------------- start-up ----------------
void setup() {
  for (uint8_t i = 0; i < 4; i++) { pinMode(MOT[i].pwm, OUTPUT); pinMode(MOT[i].in1, OUTPUT); pinMode(MOT[i].in2, OUTPUT); }
  pinMode(LED, OUTPUT);
  loadCfg(); outInv = cfg.inv;
  stopNow();
  Serial.begin(115200);
  Serial.println(F("Juno body v6.1: starting WiFi..."));

  // as in OSOYOO lesson 6: the WiFi module runs at 9600 baud
  Serial1.begin(115200);
  Serial1.write("AT+UART_DEF=9600,8,1,0,0\r\n");
  delay(200);
  Serial1.write("AT+RST\r\n");
  delay(200);
  Serial1.begin(9600);
  WiFi.init(&Serial1);
  if (WiFi.status() == WL_NO_SHIELD) {
    Serial.println(F("!! WiFi shield not found. Check E_RX->D18, E_TX->D19 and the shield power."));
    return;
  }
  Serial1.setTimeout(100);   // at most 0.1 s stuck on garbled data
  WiFi.beginAP(AP_SSID, AP_CHANNEL, AP_PASS, AP_PASS[0] ? ENC_TYPE_WPA2_PSK : ENC_TYPE_NONE);
  server.begin();
  espOk = true;
  Serial.print(F("Ready. Phone: join WiFi \"")); Serial.print(AP_SSID);
  Serial.print(F("\" (password ")); Serial.print(AP_PASS[0] ? AP_PASS : "none");
  Serial.println(F("), then open http://192.168.4.1  (motor test: http://192.168.4.1/t)"));
}

void loop() {
  cmdTick();     // USB serial commands (Pi)
  uint32_t now = millis();
  if (espOk) {
    WiFiEspClient c = server.available();
    if (c) {
      int b = c.peek();
      if (b == 'G') http(c);
      else if (b >= 0) wsData(c);
    }
    now = millis();
  }
  if (hold && (int32_t)(now - holdUntil) >= 0) setHold(false);   // the Pi stopped sending H 1: release
  if (testing && (int32_t)(now - testEnd) >= 0) { testing = false; outInv = cfg.inv; stopNow(); lastCmd = now - DEADMAN_MS; }
  if (!testing && now - lastCmd > DEADMAN_MS) { for (uint8_t i = 0; i < 4; i++) tgt[i] = 0; }
  if (now - lastRamp >= 10) { lastRamp = now; if (!testing) rampStep(); }

  // board LED: fast blink = no WiFi module; slow blink = waiting for a phone; steady = phone connected
  uint16_t period = !espOk ? 100 : (now - lastCmd < 1500 ? 0 : 500);
  if (period == 0) { if (!ledOn) { ledOn = true; digitalWrite(LED, HIGH); } }
  else if (now - lastBlink >= period) { lastBlink = now; ledOn = !ledOn; digitalWrite(LED, ledOn ? HIGH : LOW); }
}
