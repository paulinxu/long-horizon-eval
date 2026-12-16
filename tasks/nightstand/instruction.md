# Assemble a two-drawer nightstand

Build the 350 × 400 × 490 mm cabinet with both drawers, four runners, two brass pulls and four stop pins. Seat all twelve captive screws.

## Completion criteria

- All six case panels and four runners fit together. Each drawer has five panels, a pull and two stop pins. Both grooves engage the runners, and each pin projects far enough to catch its runner’s shoulder.
- Each of the eight runner screw heads and four top screw heads must be flush or at most 0.5 mm above its seat.
- Each drawer can be closed or open by up to 220 mm, independently of the other. All eight parts of each drawer must fit the same extension.
- All 26 parts and twelve screws must fit at once. Each part center must be within 3 mm of its drawing position with an orientation error below 0.012 rad. Round stop pins may spin in their bores.

The cabinet can move or turn as a unit. No opening or closing demonstration is required.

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
