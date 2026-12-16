# DeepSeek Flash workshop replays · 16 December 2026

[Download the repository ZIP](https://github.com/paulinxu/long-horizon-eval/archive/refs/heads/main.zip), extract it, and open `results/2026-12-16/<task>/index.html` in a browser. Keep the task folder intact so the player can find the videos. Select a camera to enlarge it or click a timeline timestamp to jump to that moment.

| [Chair](chair/) | [Lamp](lamp/) | [Desktop PC](desktop_pc/) |
| --- | --- | --- |
| ![Final chair view](chair/simulator/frames/00007534/oblique.png) | ![Final lamp view](lamp/simulator/frames/00003156/oblique.png) | ![Final desktop PC view](desktop_pc/simulator/frames/00004328/oblique.png) |
| [Summary](chair/summary.json) · [Actions](chair/actions.csv) · [Videos](chair/simulator/videos/) | [Summary](lamp/summary.json) · [Actions](lamp/actions.csv) · [Videos](lamp/simulator/videos/) | [Summary](desktop_pc/summary.json) · [Actions](desktop_pc/actions.csv) · [Videos](desktop_pc/simulator/videos/) |
| 0/32 parts · 2,349 actions | 0/27 parts · 1,103 actions | 0/26 parts · 205 actions |
| 1,063.1 simulated seconds | 487.8 simulated seconds | 142.75 simulated seconds |

All three trials used seed 0, high reasoning effort, and the full four-hour agent budget. Each passed its recording audit and received a valid reward of zero. Playback follows simulation time and skips planning pauses.

The original recordings use different settings. Chair used a 120 Hz solver, 5 Hz camera capture and variable-rate video. Lamp used a 240 Hz solver and 5 Hz capture, with repeated frames for 30 fps playback. Desktop PC used a 240 Hz solver and fresh camera captures at 30 fps.

Each folder includes the run settings, scores, original audit, robot actions, model timings and token counts, camera clips, final stills, and a timeline of simulator and model requests. The audit covers the full local recording. These public copies omit conversations, tool contents, provider identifiers, raw frame sequences, machine logs, and workspaces. To check the shared files, run `sha256sum -c SHA256SUMS` inside the task folder.
