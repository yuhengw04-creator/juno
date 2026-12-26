"""Make the mjlab version of Juno's MJCF from the checked juno.xml.

mjlab adds the actuators itself (from Python), so this copy has none. Changes:
  - no <actuator>, no actuator defaults, no <option> (mjlab sets the sim options)
  - sensors named the way mjlab's velocity task expects (imu_ang_vel, imu_lin_vel, ...)
  - every collision geom gets a name (needed for friction randomization and contact sensors)
  - roller geoms get priority 1, so their own friction is used against the floor
  - a site at each wheel centre: FL_foot, FR_foot, RL_foot, RR_foot
  - neck and head are fixed (no joints) for the walking/driving tasks

usage: python3 make_mjlab_xml.py SRC_juno.xml OUT_juno_mjlab.xml [--keep-head]
  --keep-head keeps the neck_yaw and head_nod joints (for the greeting task).
"""
import sys
import xml.etree.ElementTree as ET

src, out = sys.argv[1], sys.argv[2]
KEEP_HEAD = "--keep-head" in sys.argv[3:]
tree = ET.parse(src)
root = tree.getroot()

for opt in root.findall("option"):
    root.remove(opt)

top_default = root.find("default")
for d in list(top_default):
    if d.get("class") in ("sts3215", "gearmotor"):
        top_default.remove(d)
for d in top_default.iter("default"):
    if d.get("class") == "roller":
        d.find("geom").set("priority", "1")

for tag in ("actuator", "sensor", "keyframe"):
    for el in root.findall(tag):
        root.remove(el)
sensor = ET.SubElement(root, "sensor")
ET.SubElement(sensor, "gyro", name="imu_ang_vel", site="imu")
ET.SubElement(sensor, "velocimeter", name="imu_lin_vel", site="imu")
ET.SubElement(sensor, "accelerometer", name="imu_lin_acc", site="imu")
ET.SubElement(sensor, "framezaxis", name="imu_upvector", objtype="body", objname="world", reftype="site", refname="imu")
ET.SubElement(sensor, "subtreeangmom", name="root_angmom", body="base")

SHIN_NAMES = ("shin", "motor")      # shin capsule, then the gearmotor capsule
removed, named, sites = [], [], []


def walk(body):
    bname = body.get("name")
    for j in list(body.findall("joint")):
        if j.get("name") in ("neck_yaw", "head_nod") and not KEEP_HEAD:
            body.remove(j)
            removed.append(j.get("name"))
    k = 0
    for g in body.findall("geom"):
        cls = g.get("class")
        if cls == "collision":
            if bname.endswith("_shin"):
                nm = f"{bname[:2]}_{SHIN_NAMES[k]}_collision"
            else:
                nm = f"{bname}_collision" + (str(k) if k else "")
            g.set("name", nm)
            named.append(nm)
            k += 1
        elif cls == "roller":
            g.set("name", f"{bname}_collision")
            named.append(g.get("name"))
    for child in list(body.findall("body")):
        cname = child.get("name", "")
        if cname.endswith("_wheel"):
            site = ET.Element("site", name=f"{cname[:2]}_foot", pos=child.get("pos"), size="0.008",
                              rgba="0.2 0.8 0.3 1", group="5")
            body.insert(list(body).index(child), site)
            sites.append(site.get("name"))
        walk(child)


wb = root.find("worldbody")
for b in wb.findall("body"):
    walk(b)

ET.indent(tree, space="  ")
tree.write(out, encoding="unicode")
print("removed joints:", removed)
print("named geoms:", len(named), [n for n in named if "roller" not in n])
print("roller geoms:", sum("roller" in n for n in named))
print("foot sites:", sites)
