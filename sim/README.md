# Simulation model

`juno_mjlab_head.xml` is a MuJoCo (MJCF) model of Juno: body, four legs with hip and knee joints, wheels, neck turn and head nod. The meshes in `meshes/` come from the printed parts in metres; servos and wheel motors are simple blocks with the right mass. The model has no actuators; it is used for kinematics, balance checks and previews in `../motion-design/`.

View it with MuJoCo installed:

```bash
pip install mujoco
python3 -m mujoco.viewer --mjcf sim/juno_mjlab_head.xml
```

Joint names and signs are the same as in the motion files (see `../motion-design/README.md`).
