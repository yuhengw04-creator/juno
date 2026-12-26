# Motion design

Juno's moves are keyframe motions designed in Python against the robot model in `../sim/`, then played back on the real dog by `pi/body.py`. The scripts check joint limits, joint speed and balance (the centre of mass must stay inside the polygon of the wheels on the floor). Only numpy (and matplotlib for the preview renders) is needed; MuJoCo is not.

## Files

| File | What it does |
| --- | --- |
| `kin.py` | forward kinematics, centre of mass and leg IK, read from `../sim/juno_mjlab_head.xml` |
| `design_lib.py` | shared helpers: stance, timing curves, balance check, writing the motion file |
| `design_greeting.py` | greeting: sit back, lift the right front paw, wave twice, nod |
| `design_refuse.py` | refuse: shake the head, squat with the weight back, stand up |
| `design_dance.py` | dance |
| `design_walk.py`, `stand_lib.py` | experiments: a legged trot with the wheels locked, and a stand on the rear wheels (not used on the real dog) |
| `mk_motions.py` | the later tuning pass: deeper refuse, higher greeting paw, and the new `nod` and `shake` moves |
| `render_greeting.py`, `render_walk.py`, `anim*.py` | preview images and animation frames of a design |
| `make_mjlab_xml.py` | builds the simulation XML from the checked model |

## Make the motions

```bash
cd motion-design
python3 design_greeting.py out/greeting_motion.json
python3 design_refuse.py  out/refuse_motion.json
python3 design_dance.py   out/dance_motion.json
python3 mk_motions.py out          # tuning pass, edits the files in out/ in place
python3 render_greeting.py stills preview.png
```

Copy the results to `pi/motions/`. Test every new motion slowly with the dog on a box first: `python3 body.py play greeting 0.3`.

The files in `pi/motions/` are the versions that ran on the prototype. Two differ from what these scripts write:

- `refuse_motion.json` is scaled for the real body: the legs travel 56 % of the designed depth (knees reach about −71°), with a shorter hold.
- `spin_motion.json` and `twirl_motion.json` were tuned by hand; they add wheel commands (`drive`, `spin_deg`) and have no generator script here.

## Motion file format

JSON, one frame every `dt` seconds (0.02 s = 50 Hz):

- `joint_names`: `FL_hip, FL_knee, FR_hip, FR_knee, RL_hip, RL_knee, RR_hip, RR_knee, neck_yaw, head_nod`
- `joint_pos`: one row of 10 joint angles (radians, the simulation's sign convention) per frame
- `base_height`, `base_pitch`: where the body is in each frame (for previews)
- `wheel_contact`: which wheels are on the floor in each frame, in `wheel_order`
- `drive`, `spin_deg` (spin and twirl only): wheel commands in percent per frame, and the turn after which the wheels stop (read from the IMU)

Joint signs: hip + = thigh swings toward the tail, knee + = shin swings toward the tail, neck + = head turns to the dog's left, nod + = nose goes down.
