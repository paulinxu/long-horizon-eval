# Long-horizon evaluation runner

Run an exported Harbor task from its package and pinned Docker images. The task authoring project, `long-horizon-benchmark`, owns the work orders, task files, simulator, evaluator and image builds. This directory owns execution, evidence capture, playback and reporting. No command here imports a host benchmark package, builds its simulator, or searches for a sibling repository.

To inspect what the agent saw and did at each model request, [open the trajectory explorer](#explore-a-trajectory).

## Run a task

Use Python 3.11 or later, Harbor 0.24.0, Docker Engine with Compose, and FFmpeg with ffprobe and libx264. The workshop packages require a GPU and NVIDIA Container Toolkit. The four local exports are `chair`, `lamp`, `desktop_pc` and `nightstand`.

```sh
python3 -m pip install -r requirements.txt
uv tool install harbor==0.24.0
python3 run.py chair --model deepseek-flash --effort high --minutes 10
```

Use the existing `.env` or set `OPENAI_API_KEY` and `OPENAI_BASE_URL` in the process environment. The URL should point to a Responses-compatible base such as `https://gateway.example/v1`. Only the inference proxy receives the real key inside Docker. Codex gets a local placeholder. Use trusted task packages because their Dockerfiles and Compose configurations execute on the host.

The model defaults to `deepseek-flash` with high reasoning effort. The agent limit defaults to the package's configured duration. `--minutes` sets Harbor's agent timeout. Startup, verification and encoding run outside that window. A model may finish sooner. Harbor can report `AgentTimeoutError` for a timed run and still collect a valid reward. Check the exception, simulator validity and verifier reward separately.

In the staged workshop copy the simulator wall timeout is at least the agent budget plus 15 minutes for startup and collection. The task's simulation limit and verifier are unchanged. For a four-hour agent limit use `--minutes 240`. With the current exports each wrist independently defaults to `base`, so zero deltas follow the measured chassis. Select `world` on an arm to use fixed room coordinates. Earlier packages without frame selection used `world`.

The runner preinstalls Codex 0.164.0 when the local `robotworld-local/codex:0.164.0-repro` Docker image is available. Otherwise Harbor installs that version during setup. The inference service uses `python:3.11-slim-bookworm`. The runner creates the workshop's shader cache volume if absent. Run one workshop trial at a time on a single GPU.

## Startup and interruption handling

On Linux, the workshop runner checks local `nvidia-smi` output before starting Harbor. It selects the available GPU with the most free memory, reserves it for this launch and pins the simulator to its UUID. The default is **4,900 MiB free** with up to **300 seconds** of waiting. Waiting happens before the agent clock starts. The threshold is a starting point for these workshop scenes. Other applications can still use the GPU. The reservation coordinates launchers in the same host network namespace and releases on process exit or after Harbor cleanup, before video encoding.

Adjust the threshold with `--min-free-gpu-mib` and the wait with `--gpu-wait-seconds`. A zero wait probes once. A zero minimum explicitly disables both GPU checks and the reservation for hosts where GPU assignment is managed externally. A missing or invalid probe with checks enabled stops the launch before a model call. Ordinary Harbor tasks without the workshop simulator skip this preflight.

The current exports recheck free memory inside the simulator container before loading Isaac and validate the five camera images before letting the agent start. Severe renderer errors and simulator failures notify the launcher through `simulator/failure.json`. The launcher interrupts Harbor and allows time for collection. Ctrl+C and termination signals follow the same cleanup path. Each invocation has a unique `lhe.owner` label. After Harbor exits the launcher stops only containers carrying that token. It never prunes Docker or stops a job based on its age or health status.

Check `summary.json` for `score_eligible` and `reason`. Infrastructure problems or interruptions leave `reward` null. The original Harbor reward and simulator status remain available in `harbor_reward`, `native_valid_run` and the raw artifacts when present. A normal agent timeout with valid evidence can still score zero. The launcher records cancellation and cleanup details in `exit.json`. Failed attempts never trigger a new paid trial automatically.

## Transfer or update packages

An author exports tasks with the benchmark project's `scripts/build_harbor.py`. Copy an exported directory with its original `task.toml`, `instruction.md`, `environment/` and `tests/` together, or supply the directory directly. Use a new directory to keep revisions side by side.

```sh
python3 run.py /path/to/export/chair --minutes 10
```

On a new host, transfer the pinned workshop image too. With Docker's containerd image store, save the matching tagged image on the producer and load it on the runner. Verify the exact digest in the package before starting. The Dockerfile also needs the matching `long-horizon-benchmark:harbor` tag. An existing checkout is unnecessary on the runner.

```sh
docker image save -o workshop.tar long-horizon-benchmark:harbor
# Transfer workshop.tar and the exported task directory to the evaluation host.
docker image load -i workshop.tar
docker image inspect "$(python3 -c 'import tomllib; print(tomllib.load(open("tasks/chair/task.toml","rb"))["metadata"]["simulator_image"])')" --format '{{.Id}}'
```

The runner copies the task into each run's `input/` directory. It adds the recording services to `stage/`, leaving the input package and verifier unchanged. Other single-step Harbor Docker packages with an `environment/Dockerfile` can use the same model recording. The five-camera instrumentation requires the workshop simulator contract. Keep the supplied package files unchanged here and make task changes in the authoring project.

## Explore a trajectory

From the repository root, run the local read-only viewer with Python 3.11 or later.

```sh
python3 -m recorder.trajectory
```

Open [127.0.0.1:8787](http://127.0.0.1:8787/) and select a recording. The picker lists folders in `outputs/runs/` with provider recordings, newest launch first. Extract full recording ZIPs there before viewing. Use `--port 8788` for a different port. No Docker, GPU, API key or report rebuild is required. Keep the server local because full recordings contain private conversations and images.

Each step is one provider request, including interrupted attempts. Use **←** and **→** to navigate, **G** to enter a step number, or click the input token chart to jump. The address bar preserves the selected run, step and tab. Search with **/** or filter for new image inputs, context changes, simulator activity or errors. Navigation follows the filtered list.

- **Agent view** shows incoming observations, returned reasoning when available, messages and tool calls. Expand a call’s result to see what arrived afterward. Text search associates results with the step that called the tool.
- **Full context** shows the recorded input in order, developer messages, tool definitions and settings. **New only** hides the unchanged prefix shared with the previous request. **Raw** exposes the underlying JSON and recorded stream.
- **Simulator** shows the most recent public camera views at request start and exchanges begun before the next request. A script can receive observations that the model never sees.
- **Manuals** opens the run’s own instructions, assembly PDF, robot guide, motion examples and client when saved. With Poppler’s `pdfinfo` and `pdftoppm` installed, the PDF has a zoomable page preview. Otherwise it opens in the browser’s PDF viewer.
- **Token usage** switches between one step, the cumulative count through that step and the whole run. Cached tokens are part of input, and reasoning tokens are part of output. Missing counts are flagged and excluded from totals.

## Read a run

For runs you launch locally, open the chronological index at `outputs/index.md` or a directory in `outputs/runs/`. Names follow `YYYY-MM-DD_HH-MM-SS_task_model` using the launch time in Shanghai (UTC+8). Sort by name for oldest first. Repeated starts of the same task and model in one second get a suffix such as `_02`. ZIPs in `outputs/archives/` share their run's name. Custom output locations keep ZIPs beside the run. Use `index.html` for local playback or `summary.json` for analysis. The recording includes agent files, model messages and image data. Keep it private unless reviewed for sharing.

| Location | Evidence |
| --- | --- |
| `run.json`, `job.json`, `hooks/` | Versions, seed, budgets, file hashes, launch settings and the recording code used for this run |
| `timeline.jsonl` | Chronological index of model requests, responses, messages, tool calls, token reports and simulator exchanges. `seconds` tracks real time from agent start. `sim_seconds` and `tick` give the corresponding position in playback |
| `inference/provider/`, `model-requests.csv` | Sanitized request bodies, timestamped streaming events or response JSON, IDs, HTTP status, response timings, errors and per-call usage. Repeated inline media are stored once by SHA-256. A call still open when the service stops can have metadata but no final index row. |
| `reasoning.jsonl`, `messages.jsonl` | Reasoning events and summaries returned by the upstream model, plus separate agent updates explaining decisions. Availability depends on the provider. Encrypted items stay opaque. |
| `tools.jsonl`, `usage.jsonl` | Tool arguments, call IDs, outputs and cumulative and per-request token counts. Input already includes cached tokens. |
| `simulator/requests.jsonl` | Each simulator exchange, including readiness, timestamps, request bytes, response hashes, feedback and public robot state. For camera responses the original PNG is stored by path and hash instead of repeating base64. |
| `simulator/ticks.jsonl` | Initial state and each 120 Hz evaluation tick, linked to request and action IDs. Chassis, wrist and elbow measurements include wrist positions and elbow heights relative to the chassis. Changed part poses carry forward until the next tick that updates them. |
| `simulator/solver.jsonl` | When physics runs faster than evaluation, this file records the intermediate positions and orientations between ticks. Each row identifies the preceding `tick` and the one-based `substep`. Apply its part changes to that tick’s state. |
| `simulator/frames.jsonl`, `simulator/frames/` | Original camera frames with simulation ticks, wall timestamps and hashes. Public replies and intermediate renders have distinct source labels. |
| `simulator/videos/` | Five synchronized MP4 streams at a constant 30 fps and 1× simulation speed. Each clip covers up to 300 simulated seconds (9,000 frames). The index maps output frames to camera exposures and records ffprobe timing checks. |
| `actions.csv` | Accepted actions, resolved arm reference frames, increments, gripper targets, base commands, feedback, ticks and frames |
| `harbor/` | Original job, trial and verifier results, workspace, native Codex session, trajectory, images and simulator evidence |
| `simulator.log`, `harbor.log` | Service and launch diagnostics |

The `--minutes` option sets the real-time agent budget. All workshop videos use the physics clock. For example, a ten-minute evaluation with 131 simulated seconds produces one 131-second MP4 per camera. Planning and inference pauses add no playback time. The player shows both clocks and jumps to the corresponding simulation tick when you select an event.

In `simulator/recording.json`, `physics_hz` is the episode clock used for evaluation and video. `solver_hz` and `solver_steps` describe the native physics integration. With a 240 Hz solver and 120 Hz evaluation, odd `solver_step` values appear in `solver.jsonl` and even values in `ticks.jsonl`. The initial state is step zero. Only evaluation ticks carry scores. Earlier recordings without solver metadata use the original tick audit.

By default, the recorder captures all five views **30 times per simulated second**, once every four ticks at 120 Hz. It uses the public observation when an action ends on a scheduled frame and renders intermediate views during motion. It also saves every public observation, including those between video frames. Higher capture rates cost real time and storage. Use `--video-hz 5` for fewer renders or `--video-hz 0` to keep only public exposures. The MP4s stay at 30 fps with either setting.

Each video frame shows the latest exposure available at its start time. The encoder repeats an image when needed and uses the last observation when several share a tick. The terminal state remains available as five still images. If the simulation ends partway through a video frame, the MP4 finishes that frame, adding less than 1/30 second. In `simulator/videos/index.json`, `duration_seconds` tracks the simulation and `encoded_duration_seconds` gives the MP4 playback length per camera. Each exposure's `first_frame` and `frame_count` identify its output frames within the clip. A run with zero simulated seconds keeps the stills and has no video clips.

If the simulator exits before writing its final recording, the report can recover video through the last contiguous physics tick. It checks the clock against the simulator manifest, keeps the original logs intact and writes `simulator/recovery.json`. The video index marks these clips with `partial_recording`. The audit stays incomplete and a missing reward stays unscored. The action count in this case covers only requests with a recorded response.

To rebuild a report and re-encode existing frames at 30 fps, use the first command below. To reuse existing simulation-time MP4s, including older variable-rate clips, add `--reuse-videos`. Older wall-clock videos are rebuilt from the raw frames even with this option. Tests use fixtures and require no model credentials or GPU.

```sh
python3 -m recorder.report outputs/runs/RUN_NAME
python3 -m unittest discover -s tests -v
```

`audit.json` cross-checks the simulator's action count, tick sequence, original PNG hashes and video coverage. To create a ZIP with a checked SHA-256 manifest, run `python3 -m recorder.archive outputs/runs/RUN_NAME`. When a run has simulation videos, this also writes a smaller `-videos.zip` with just the MP4s. Extract the full ZIP before opening `index.html` so the player can read the relative video and evidence paths.
