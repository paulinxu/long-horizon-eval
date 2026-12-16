# Assemble a dining chair

Build the chair from the two side frames, five cross members, plywood seat and 24 pieces of hardware.

## Completion criteria

- The two rails, stretcher and two back slats span the frames in their matching pockets. Each end has a connector bolt aligned with a barrel nut. Both the cylinder and the threaded hole of each nut must line up.
- The seat rests on both rails with its grooves over the keys and its rear edge against the stops. All four short screws point up through the cleats into the seat.
- All 32 parts must fit together at once. Each part must be within 3 mm of its drawing position with an orientation error below 0.012 rad. Each bolt and seat screw head must also be within 1 mm of its seat. Spin about a fastener’s shank is unrestricted.

The chair can move or turn as a unit. The floor guides may stay raised.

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
