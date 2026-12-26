# CAD

- `print/` — every printed part as an STL, one file per part, in millimetres. Each file is a closed solid that fits a Bambu Lab A1 mini (180 × 180 × 180 mm).
- `step/` — STEP files for the parts that have them (the two body trays). The other parts are published as STL only.

Coordinates: x points forward (toward the head), y to the dog's left, z up. Leg and hip files are named by position: FL = left front, FR = right front, RL = left rear, RR = right rear.

All parts were printed in PLA on a Bambu Lab A1 mini.

## Parts

Print every file once; the four leg positions have their own files.

| Folder | Part | Size (mm) | Lay this face on the plate | Supports | Notes |
| --- | --- | --- | --- | --- | --- |
| body | `tray_front` | 166 × 130 × 66 | floor | none | front half of the body; joins `tray_rear` at x = 0 |
| body | `tray_rear` | 173 × 130 × 66 | floor | none | rear half of the body |
| body | `roof_front` | 161 × 175 × 10 | top face | none | the Raspberry Pi hangs upside down on its four 7 mm posts underneath (4 × M2.5×6 self-tapping), USB ports toward the tail |
| body | `roof_rear` | 178 × 175 × 18 | top face | none | nearly fills the bed: centre it, no brim. Carries the leash bar and the slot for the servo battery switch |
| body | `hip_pod_FL/FR/RL/RR` | 50 × 50 × 55 | flange | auto | one pod per hip servo, screwed to the body wall from inside |
| body | `carry_handle` | 144 × 26 × 62 | feet | auto | 8 × M3×12 from inside the body, up through the roofs into the handle feet. Fit the handle before the Pi |
| body | `neck_cradle` | 41 × 38 × 24 | auto | auto | holds the neck-turn servo |
| body | `belly_guard` | 120 × 71 × 20 | auto | auto | guard ring under the belly |
| body | `battery_cradle` | 62 × 102 × 25 | the side that touches the body, arms up | none | clips the 2×18650 wheel battery box under the belly |
| body | `joint_shim_L/R` | 1 × 15 × 55 | flat | none | 1 mm shims in the joint between the two trays |
| legs | `upper_leg_FL/FR/RL/RR` | 28 × 43 × 119 | auto | auto | holds the knee servo |
| legs | `thigh_cover_FL/FR/RL/RR` | 46 × 50 × 122–127 | auto | auto | snaps onto the upper leg: hook one wall first, then press the other |
| legs | `lower_leg_FL/FR/RL/RR` | 28 × 43 × 144 | auto | auto | carries the wheel motor bracket |
| head_neck | `neck` | 138 × 47 × 151 | the long straight back edge, placed diagonally on the plate | none | no brim |
| head_neck | `head` | 97 × 111 × 85 | top face (print upside down) | small tree support under the muzzle | camera inside |
| leash_reel | `reel_frame`, `reel_lid` | 141 × 28 × 174 | flat side | auto | the retractable leash reel at the tail; place diagonally |
| leash_reel | `reel_t`, `reel_dock` | 31 × 29 × 27, 45 × 52 × 37 | auto | auto | the dock holds the reel on the body |

"auto" = use **Auto orient** in Bambu Studio, then check the preview.

Not included: the wheel couplings and spacers. The gear motors, motor brackets, mecanum wheels and servos are bought parts (see `docs/BOM.md`).

## Printing with Bambu Studio (A1 mini)

1. **Printer and material.** In the top-left panel choose *Bambu Lab A1 mini 0.4 nozzle*, filament *Bambu PLA Basic* (or any PLA), process *0.20mm Standard @BBL A1M*.
2. **Import.** *File → Import → Import 3MF/STL/STEP…* (Ctrl+I) and pick the files from `print/`. Several small parts can share one plate.
3. **Place the part.** Use *Lay on face* (F) and click the face named in the table. For parts marked "auto", click **Auto orient** and check that the largest flat face is on the plate. Large parts go in the middle of the plate.
4. **Strength** (process panel → *Strength*):
   - shells and covers (trays, roofs, head, thigh covers, reel lid): 3 wall loops, 15 % gyroid infill;
   - load-bearing parts (upper and lower legs, hip pods, neck, neck cradle, carry handle): 4 wall loops, 30 % gyroid infill.
5. **Supports** (process panel → *Support*): leave *Enable support* off for parts marked "none". Elsewhere turn it on with type *tree(auto)* and *On build plate only*, slice, and look at the preview: if no green support appears, turn it back off.
6. **Slice and print.** *Slice plate* (Ctrl+R), check the preview layer by layer, then *Print plate* (Ctrl+P) to send it over WiFi, or *Export G-code* and copy it to the printer's microSD card.
7. **Plate.** Textured PEI plate, cleaned with soap and water. Let the plate cool before taking large flat parts (trays, roofs) off, so they do not warp.
