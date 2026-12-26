# Juno

![Juno](docs/juno.jpg)

Juno is a wheel-legged robotic guide dog prototype for blind and low-vision college students. The use case is indoor wayfinding: walking into an unfamiliar campus building and finding a specific room. The user holds the retractable leash, Juno leads, and Juno can refuse to go when the way ahead is not safe ("intelligent disobedience").

Senior Capstone, Industrial Design (BFA), University of Illinois Urbana-Champaign, Fall 2026 (ARTD 401).
Yuheng (Leo) Wang · [leosportfolio.com](https://leosportfolio.com/)

## What is in this repository

| Folder | Contents |
| --- | --- |
| `cad/` | STEP and STL files of every printed part, with print settings for Bambu Studio (`cad/README.md`) |
| `pi/` | Software for the Raspberry Pi 5: control page, voice, lidar mapping, servo and wheel control |
| `mega/` | Arduino Mega 2560 sketch for the four mecanum wheels, plus a browser page for testing the motors |
| `motion-design/` | Scripts that design the keyframe motions (greeting, refuse, dance, walk) against the joint limits and balance |
| `sim/` | MuJoCo model of Juno (MJCF + meshes), used for motion design |
| `docs/` | Bill of materials (`BOM.md`), assembly guide (`ASSEMBLY.md`) and wiring diagrams (`wiring/`) |

## Hardware

- Raspberry Pi 5 (main computer)
- 10 × Feetech STS3215 7.4 V bus servos: hip and knee on each leg, neck turn, head nod; driven through a URT-2 bus adapter
- 4 × mecanum wheels with encoder gear motors, driven by an Arduino Mega 2560 with an ESP8266 WiFi shield
- RPLIDAR C1 2D lidar, mounted under the belly
- BNO055 IMU on the Pi's I2C bus
- M5Stack UnitV camera (K210) in the head
- Retractable leash reel at the tail, carry handle on the back

To build one: print the parts (`cad/README.md`), buy the parts in `docs/BOM.md`, assemble with `docs/ASSEMBLY.md`, then set up the software below.

## Wiring

![Wiring overview](docs/wiring/wiring-overview.png)

The IMU pins on the Pi 5 header are shown in [`docs/wiring/pi5-imu-wiring.png`](docs/wiring/pi5-imu-wiring.png).

## Software overview

`pi/brain.py` is the main program. It serves two pages from the Pi:

- `https://<pi-address>:8443/` — the voice page for the user, in English or Chinese. Juno's conversation runs through a language-model API (Anthropic); the role and rules are in `persona.md`. A safety layer checks every action before it reaches the body, and plain "stop" always works, with or without the model.
- `https://<pi-address>:8443/control` — the operator page: joystick, motion buttons, leg relax / lock / stand, lidar view and mapping, camera.

<p><img src="docs/screens/control-page.png" alt="Control page" width="72%"> <img src="docs/screens/voice-page.png" alt="Voice page" width="24%"></p>

Other modules:

- `body.py` — servos, wheels and IMU. Also a command-line tool for calibration (the commands are listed at the top of the file).
- `lidar.py` — reads the RPLIDAR C1 and builds a 2D occupancy map by scan matching (no wheel odometry).
- `explore.py` — frontier exploration: Juno drives to the edge of what it has seen until the room is mapped, then returns to the start.
- `ears.py` — on-device speech recognition and text-to-speech with sherpa-onnx (`ears_install.sh` downloads the models).
- `unitv_snap.py` — takes one picture from the UnitV camera.

### Set up the Pi

On Raspberry Pi OS (64-bit), once:

```bash
sudo raspi-config nonint do_i2c 0                 # turn on I2C for the IMU
sudo usermod -aG dialout $USER                    # serial ports for the servo board, Mega, lidar and camera
echo "usb_max_current_enable=1" | sudo tee -a /boot/firmware/config.txt   # full USB current from a power bank
sudo reboot
```

### Run it

Copy the `pi/` folder to the Pi as `~/juno`, then install and start it. Before the first run on the real dog, do the *First-time calibration* below; until then the move buttons stay grey (the wheels work without it).

```bash
cd ~/juno
python3 -m venv --system-site-packages venv
venv/bin/pip install -r requirements.txt
echo "<your API key>" > .anthropic_key      # optional; without it Juno answers with fixed lines
JUNO_BODY=real venv/bin/python3 brain.py      # without JUNO_BODY=real the body is simulated
```

With `JUNO_BODY=real` the dog stands up slowly to its saved pose as soon as the program starts, so have it on the floor or on a box, not at a table edge. Set `JUNO_AUTOSTAND=0` to leave the legs as they are (the start-up service does this).

The pages are on port 8000 (http). The voice page needs https for the microphone: put a `cert.pem` and `key.pem` next to `brain.py` (a self-signed pair is fine, e.g. `openssl req -x509 -newkey rsa:2048 -nodes -keyout key.pem -out cert.pem -days 365 -subj /CN=juno`) and Juno also serves https on 8443.

To start Juno at power-on and fall back to Juno's own WiFi when the phone hotspot is missing: `sudo bash setup/install_boot.sh`. The service files assume the Pi user is `leo` and the code is in `~/juno`; change the paths in `setup/` for your own Pi.

Networks: the Pi first joins the phone hotspot it already knows. After 40 s without it, it starts its own WiFi **Juno-Pi** (control page at `http://10.42.0.1:8000/control`). The Mega has a separate backup WiFi **Juno-wheels** (`http://192.168.4.1`) that drives the wheels only. Both use the password `juno1234`; change it in `setup/install_boot.sh` and in `AP_PASS` in `Juno_body.ino`.

### Using the control page

- Nothing moves until you press and hold **Hold to arm**; tap it again to disarm. The big **STOP** button stops the wheels and freezes the legs where they are.
- Joystick: drive the mecanum wheels. Letting go, closing the page or losing the connection stops the wheels within a second.
- Moves: greet, refuse, nod, shake head, dance, spin, twirl. Expand the Moves card (corner button) to see a preview of each move. The **Move speed** slider sets how fast they play (150 % by default; `JUNO_MOTION_SPEED=1.5`); try new moves slower first.
- Legs: **Relax** (servos go limp, hold the dog), **Lock**, **Stand**, **Save pose**. To fix a leg: Relax, set it by hand, Lock, Save pose.
- Lidar: **Live** scan around the dog, **Map** built while driving, **Explore** to let Juno map a room by itself (it drives to the edges of what it has not seen, then returns to the start), and saved maps that are recognised again at the next start.

### First-time calibration

Put the dog on a box with all four wheels off the ground, then:

```bash
python3 body.py ports        # finds the servo board, the Mega and the lidar
python3 body.py free         # servos go limp; pose the legs by hand
python3 body.py save-stand   # store this pose as "stand"
python3 body.py nudge 1      # move joint 1 a little; repeat for joints 1-10
python3 body.py sign 1 +1    # +1 if it moved the expected way, -1 if not
python3 body.py stand        # back to the stand pose
```

Lidar direction: on the control page, put a box 30–80 cm in front of the dog and press **Set front**, then on its left and press **Set left**. Keep clear of the dog for the first 4 s after start-up, while it learns which directions its own legs block.

### Mega

Open `mega/Juno_body/Juno_body.ino` in the Arduino IDE (board: Arduino Mega 2560; library: WiFiEsp) and upload. The phone pages the Mega serves are in `mega/pages/`; after editing them run `python3 mega/pages/make_pages.py` to rebuild the headers. `mega/Juno_motor_test.html` tests each wheel from a computer over USB (Chrome or Edge). Wheel numbers: 1 left front, 2 right front, 4 left rear, 8 right rear. The Pi talks to the Mega over USB serial; the Mega's own WiFi page is a backup remote.

### Tests

```bash
cd pi
python3 tests_body/t_body.py                  # servo / wheel / motion logic against fake hardware
JUNO_FAKE_LLM=1 JUNO_PORT=8077 python3 brain.py &
python3 tests/t_brain.py                      # safety layer and API, with fixed lines instead of the model
```

## Credits

- The software in `pi/`, `mega/` and `motion-design/` was written with AI assistance (Claude, Anthropic).
- Mega motor pin assignments and the WiFi shield set-up follow the OSOYOO Mecanum Wheel Robot Car (Mega2560) lesson code.
- Libraries and models that are installed separately, not included here: [WiFiEsp](https://github.com/bportaluri/WiFiEsp) for the Mega; [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) with the SenseVoice, Silero VAD and Piper voice models, downloaded by `ears_install.sh` under their own licenses.

## License

Software (`pi/`, `mega/`, `motion-design/`): MIT, see `LICENSE`.
CAD and model files (`cad/`, `sim/`): [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
