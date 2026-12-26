# Bill of materials

Prices are what was paid in Fall 2026 (USD), where recorded.

## Electronics

| Item | Qty | Used for | Unit price | Source / link |
| --- | --- | --- | --- | --- |
| Raspberry Pi 5 + Active Cooler | 1 | main computer | — | Raspberry Pi approved resellers |
| USB power bank for the Pi (5 V, USB-C PD) | 1 | Pi power | 37.99 | Amazon |
| microSD card, 32 GB or more (Raspberry Pi OS) | 1 | Pi storage | — | any |
| Feetech STS3215 7.4 V 19 kg·cm bus servo | 10 | hips ×4, knees ×4, neck turn, head nod | 25.00 | Feetech / Waveshare resellers |
| URT-2 bus servo adapter (USB ↔ TTL servo bus) | 1 | Pi ↔ servos | — | Feetech resellers |
| OSOYOO Omni-Directional Mecanum Wheel Robot Car Kit (Arduino Mega 2560 version) | 1 | Mega 2560, Model Y motor driver, ESP8266 WiFi shield, 4 mecanum wheels, 4 encoder gear motors, 2×18650 battery box; the acrylic chassis is not used | — | OSOYOO |
| 18650 Li-ion cells (flat top, protected) | 2 | wheel battery | — | any |
| 4×AA battery holder with switch and leads | 1 | servo battery | 8.39 (pack) | DAIERTEK, Amazon |
| AA NiMH rechargeable cells + charger | 4 (+4 spare) | servo battery | — | e.g. Panasonic eneloop |
| SLAMTEC RPLIDAR C1 (with its USB adapter board) | 1 | 2D lidar under the belly | — | SLAMTEC resellers |
| BNO055 9-axis IMU breakout | 1 | body orientation, on the Pi's I2C pins | — | e.g. Adafruit |
| M5Stack UnitV (K210) | 1 | camera in the head | — | M5Stack |
| Motor extension cables (about +10 cm) | 4 | wheel motors to the motor board | — | any |
| Short USB cables, right-angle where possible (USB-A to USB-B for the Mega; others to suit the URT-2, lidar adapter and camera) | 4 | Pi connections | — | any |
| Dupont jumper wires (female–female) | ~10 | IMU, WiFi shield | — | any |

## Printed parts

PLA. 32 printed parts, 1,914 cm³ if printed solid; with the infill settings in `cad/README.md` plan on about two 1 kg spools. See `cad/README.md` for the part list and print settings.

## Hardware

Approximate counts from the CAD model. An M2/M3 socket-head screw assortment covers everything.

| Item | Qty |
| --- | --- |
| M2×6 screw (servo horns and servo bodies) | 22 |
| M3×6 screw | 16 |
| M3×8 screw (hip pods, roofs, reel) | 36 |
| M3×10 screw (tray joint, belly guard, battery cradle) | 18 |
| M3×12 screw + M3 nut (motor board) | 4 |
| M3×12 screw (carry handle, from inside) | 8 |
| M2.5×6 self-tapping screw (Raspberry Pi to the front roof) | 4 |
| Velcro strip (servo battery under the rear roof) | 1 |

## Tools

Bambu Lab A1 mini (or any printer with a 180 mm bed), hex keys, small Phillips screwdriver, soldering iron (only for the IMU header pins), Arduino IDE, a computer to flash the Pi's SD card.
