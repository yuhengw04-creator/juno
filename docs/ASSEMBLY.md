# Assembly

The order that worked for the prototype. Part names match the files in `cad/print/`; screws are listed in `docs/BOM.md`; connections are in `docs/wiring/wiring-overview.png`.

Directions: front = head, left and right = the dog's own left and right. FL = left front, FR = right front, RL = left rear, RR = right rear.

## 0. Before you start

1. Print every part in `cad/print/` (settings in `cad/README.md`).
2. **Give each servo its ID.** New STS3215 servos all have ID 1, so they must be numbered one at a time:
   - Download Feetech's FD debug software (FD.exe, from the official Feetech FTServo repository on Gitee). If no COM port appears, install the URT-2 CH343 USB driver from the same place.
   - Plug **one** servo into the URT-2, switch the servo battery on, connect the URT-2 to the computer.
   - In FD: choose the COM port, baud 1000000, *Open*, *Search*. Select the servo, open *Programming*, change *ID*, *Save*. Search again to confirm, then label the servo.
   - Keep only one FD window open; a second window holds the COM port.

| ID | Joint |
| --- | --- |
| 1 / 2 | FL hip / FL knee |
| 3 / 4 | FR hip / FR knee |
| 5 / 6 | RL hip / RL knee |
| 7 / 8 | RR hip / RR knee |
| 9 | neck turn |
| 10 | head nod |

3. Flash Raspberry Pi OS (64-bit) to the microSD card and set the user name to `leo` (or change the paths in `pi/setup/` to your own user).

## 1. Body

1. Join `tray_front` and `tray_rear` at x = 0 with the two `joint_shim` plates between the joint strips: 3 × M3×10 on each side, screw heads on the front half.
2. Screw a `hip_pod` onto each corner of the body wall with 4 × M3×8 from inside.
3. Screw the four hip servos (IDs 1, 3, 5, 7) into the pods with M2×6.

## 2. Legs

For each leg (the files are named by position):

1. Fit the knee servo (IDs 2, 4, 6, 8) into `upper_leg_*` and mount the upper leg on its hip servo horn with M2×6.
2. Mount `lower_leg_*` on the knee servo horn. Fix the wheel gear motor and its metal bracket (from the OSOYOO kit) to the lower leg, then the mecanum wheel. Leg wheel order for the motor board: FL → B K3, FR → B K1, RL → A K3, RR → A K1.
3. Snap `thigh_cover_*` onto the upper leg: hook one wall on first, then press the other wall over. To remove it, pry the cable-side wall first.

Route each motor cable into the body; add an extension of about 10 cm where it does not reach.

## 3. Electronics in the body

1. Model Y motor board in the middle of the floor between the hips: 4 × M3×12 with nuts.
2. Arduino Mega 2560 with the ESP8266 WiFi shield on top. Wire the shield (E_RX → D18, E_TX → D19) and the motor board pins as in the wiring diagram, and upload `mega/Juno_body` before closing the body (see the main README).
3. URT-2 servo adapter. The servo bus runs on two chains: port 1 = 9 → 10 → 1 → 2 → 3 → 4, port 2 = 5 → 6 → 7 → 8. Servo battery leads go to the URT-2 power terminal.
4. Servo battery (4×AA holder with switch): Velcro it under `roof_rear` so the slide switch sits in the roof's slot.
5. Wheel battery (2×18650 box): screw `battery_cradle` under the belly with 4 × M3×10 from inside the body, wire the box to the motor board, then push the box up into the cradle until both arms click. Pull the rear arm's lip to take it out.
6. Screw `belly_guard` under the belly (2 × M3×10 per wall, from inside). Mount the RPLIDAR C1 under the belly with a clear view all round, and run its USB lead into the body.
7. BNO055 IMU inside the body on four jumper wires to the Pi header (pin 1 3.3 V, pin 3 SDA, pin 5 SCL, pin 6 GND). Solder the header pins to the breakout first.

## 4. Neck and head

1. Neck-turn servo (ID 9) in `neck_cradle` at the front of the body; mount `neck` on its horn.
2. Nod servo (ID 10) in `head`, then mount the head on the neck arms.
3. UnitV camera inside the head, upside down (the software turns the picture 180°). Run its USB lead down the neck.

## 5. Roofs

1. Screw `carry_handle` to the two roofs first: 8 × M3×12 from underneath, up through the roofs into the handle feet.
2. Hang the Raspberry Pi 5 upside down under `roof_front` on its four posts (4 × M2.5×6 self-tapping), USB ports toward the tail. Plug in the four USB leads (URT-2, Mega, lidar, camera), the IMU wires and the power bank.
3. Lay both roofs on the body and screw down the lugs.

## 6. Leash reel

Screw `reel_dock` to the rear of the body. Assemble `reel_frame`, the leash spring and spool from a retractable dog leash, `reel_lid` (4 × M3×8) and `reel_t`, then seat the reel in the dock.

## 7. First power-on

Follow *First-time calibration* in the main README with the dog on a box, all four wheels off the ground.
