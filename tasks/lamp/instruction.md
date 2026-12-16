# Assemble an adjustable LED desk lamp

Build a complete three-pivot lamp on the loose weighted base, including the power lead and its three clips.

## Completion criteria

- The yoke sits flat on its pad with all four mounting screws seated.
- The shoulder, elbow and head pivots each have an aligned fork and eye, two friction discs, an axle, a wave washer and a locknut.
- Both keyed plugs fit their sockets. The continuous lead runs through the matching clips at the one-, two- and three-stripe marks. Two clips belong on the lower link and one on the upper link.
- All 27 parts and their connections must fit at once. Rigid connections allow up to 3 mm of position error and less than 0.012 rad of orientation error. The tighter limits in the manual also apply.

The lamp may move or turn as a unit. The pivots can rotate about their axles. Switching on the lamp and aiming at the cards are optional.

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
