# Assemble a MicroATX desktop PC

Build the desktop in the supplied chassis using the parts in the service trays. The finished PC has 32 GB of memory, a slot-powered graphics card and a SATA system drive.

## Completion criteria

- The motherboard sits squarely on all four standoffs. The keyed processor sits flat in its socket with the cooler centered over it.
- A2 and B2 each contain one fully seated 16 GB module. A1 and B1 are empty.
- The graphics card fits the PCIe slot and its bracket meets the case. The SSD sits in the caddy with both SATA blades mated to the backplane. The exhaust fan sits on its shelf with the airflow mark pointing up.
- All 15 M3 screws occupy distinct seats. Both ends of the ATX and EPS harnesses and both fan plugs fit their matching sockets, for six connections in total.

All 26 parts must fit the chassis drawing at the same time. A power-on test is unnecessary.

See `assembly-manual.pdf` for the parts and their connections and `robot-manual.md` for controls and examples.

## Trial access

Work in `/work`. Use the public HTTP interface at `http://simulator:8080` to control the live workshop. The Python client, manuals and motion examples are available locally. Each observation includes five views. The `head` camera follows the chassis and mast. The overhead and oblique views stay fixed, and the two wrist cameras follow the hands. This example reads the current state without moving the robot.

```python
import os
from client import Client

robot = Client(os.environ["LHB_ENDPOINT"])
obs = robot.observe()
print(obs["task"]["id"], obs["episode"], obs["time"])
print(list(obs["cameras"]))
```

Each arm independently defaults to `"reference_frame": "base"`. For driving or carrying, send zero translation and rotation deltas to keep the wrist relative to the moving chassis. Keep the intended jaw target. The controller follows the measured chassis each physics step, so leave chassis travel out of the arm deltas. For a target fixed in the room, set `"reference_frame": "world"` on that arm. Both deltas use the selected axes. Observed wrist poses always use world coordinates. See `robot-manual.md` for examples and limits.

Completion is automatic when the assembly matches the drawing. The trial ends when you finish or leave the session. Only the simulated assembly counts toward the result.
