"""Build a replayable record from one local Harbor job without rerunning it."""

import csv
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from recorder.audit import verify
from recorder.layout import update_index
from recorder.video import encode


def load(path):
    return json.loads(path.read_text()) if path.is_file() else {}


def rows(path):
    if path.is_file():
        with path.open() as data:
            for line in data:
                if line.strip():
                    yield json.loads(line)


def save_rows(path, items):
    with path.open("w") as f:
        for item in items:
            f.write(json.dumps(item, ensure_ascii=False) + "\n")


def csv_table(path, items):
    if not items:
        return
    with path.open("w", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(dict.fromkeys(k for item in items for k in item)))
        writer.writeheader()
        writer.writerows(items)


def unix(stamp):
    return datetime.fromisoformat(stamp).timestamp()


def iso(timestamp):
    return datetime.fromtimestamp(timestamp, timezone.utc).isoformat(timespec="microseconds")


def model_evidence(out, event):
    """Use per-request metadata as well as the completion log for interrupted streams."""
    provider = out / "inference/provider"
    requests = []
    reasoning = []
    for path in sorted(provider.glob("*/metadata.json")):
        record = load(path)
        rid = record["request_id"]
        response = path.parent / "events.jsonl"
        stats = record.get("usage") or {}
        row = {
            k: record.get(k)
            for k in (
                "request_id",
                "model",
                "method",
                "path",
                "state",
                "status",
                "response_status",
                "started_at",
                "ended_at",
                "elapsed_ms",
                "first_byte_ms",
                "event_count",
                "request_bytes",
                "response_bytes",
                "response_id",
                "error",
                "provider_error",
            )
        }
        row.update(
            input_tokens=stats.get("input_tokens"),
            output_tokens=stats.get("output_tokens"),
            cached_tokens=(stats.get("input_tokens_details") or {}).get("cached_tokens"),
            reasoning_tokens=(stats.get("output_tokens_details") or {}).get("reasoning_tokens"),
        )
        requests.append(row)
        event(
            unix(record["started_at"]),
            "model",
            f"{rid} · {record['method']} {record['path']}",
            path.parent / "request.json",
        )
        if record.get("ended_at"):
            event(
                unix(record["ended_at"]),
                "provider",
                f"HTTP {record['status']} · {record.get('response_status') or record['state']} · {record['elapsed_ms']} ms",
                response if response.is_file() else path.parent / "response.json",
            )
        # Index only fields actually sent by the model API. Opaque items stay opaque.
        parts = []
        for n, item in enumerate(rows(response), 1):
            data = item.get("data")
            if not isinstance(data, dict):
                continue
            kind = data.get("type")
            if kind in (
                "response.reasoning_text.done",
                "response.reasoning_summary_text.done",
            ) and data.get("text"):
                parts.append({"source": kind, "time": item["ts"], "line": n, "text": data["text"]})
        if not parts:
            parts = [
                {
                    "source": "summary_text",
                    "time": record.get("ended_at") or record["started_at"],
                    "text": text,
                }
                for text in record.get("reasoning_summaries", [])
                if text
            ]
        for part in parts:
            reasoning.append({"request_id": rid, **part})
            event(unix(part["time"]), "reasoning", "Provider reasoning record", out / "reasoning.jsonl")
    csv_table(out / "model-requests.csv", requests)
    save_rows(out / "reasoning.jsonl", reasoning)
    return requests, len(reasoning)


def agent_evidence(out, trial, event):
    tools, messages, usage = [], [], []
    reported = []
    totals = Counter()
    for session in sorted((trial / "agent/sessions").rglob("*.jsonl")):
        for r in rows(session):
            stamp = r["timestamp"]
            p = r["payload"]
            t = p.get("type")
            if r["type"] == "response_item":
                if t == "message" and p.get("role") == "assistant":
                    msg = "\n".join(i.get("text", "") for i in p.get("content", []))
                    messages.append(dict(time=stamp, text=msg))
                    event(unix(stamp), "message", msg, out / "messages.jsonl")
                if t in (
                    "function_call",
                    "custom_tool_call",
                    "function_call_output",
                    "custom_tool_call_output",
                ):
                    call = t.endswith("_call")
                    row = dict(time=stamp, type=t, call_id=p.get("call_id"), name=p.get("name"))
                    if call:
                        data = p.get("arguments", p.get("input"))
                        try:
                            row["arguments"] = json.loads(data)
                        except (TypeError, ValueError):
                            row["arguments"] = data
                    else:
                        value = p.get("output")
                        row["output"] = (
                            value
                            if isinstance(value, str)
                            else {"media_in": str(session.relative_to(out))}
                        )
                    tools.append(row)
                    event(
                        unix(stamp),
                        "tool" if call else "result",
                        f"{p.get('name', 'Tool result')} · {p.get('call_id')}",
                        out / "tools.jsonl",
                    )
            # The last tool can be interrupted after its model response arrives
            # but before Codex publishes the corresponding aggregate token_count.
            if r["type"] == "token_usage_record" and p.get("usage"):
                totals.update(p["usage"])
                reported.append(
                    {
                        "time": stamp,
                        "response_id": p.get("response_id"),
                        "last_token_usage": p["usage"],
                        "total_token_usage": dict(totals),
                    }
                )
            if r["type"] == "event_msg" and t == "token_count" and p.get("info"):
                usage.append({"time": stamp, **p["info"]})
    usage = reported or usage
    for u in usage:
        event(unix(u["time"]), "usage", "Token usage", out / "usage.jsonl")
    returned = {t["call_id"] for t in tools if t["type"].endswith("_output")}
    missing = [
        t["call_id"] for t in tools if t["type"].endswith("_call") and t["call_id"] not in returned
    ]
    for file, items in [("tools", tools), ("messages", messages), ("usage", usage)]:
        save_rows(out / (file + ".jsonl"), items)
    return (
        sum(t["type"].endswith("_call") for t in tools),
        len(messages),
        usage[-1]["total_token_usage"] if usage else {},
        missing,
    )


def simulation_evidence(sim, event, default_frame="world"):
    commands = []
    n = 0
    for row in rows(sim / "requests.jsonl"):
        n += 1
        title = f"{row['method']} {row['path']} · HTTP {row['status']} · tick {row['tick']}"
        event(row["timestamp_ns"] / 1e9, "robot", title, sim / "requests.jsonl")
        if row.get("action_id") is None:
            continue
        a = row.get("request") or {}
        entry = {
            "action": row["action_id"],
            "request_id": row["request_id"],
            "started_at": iso(row["timestamp_ns"] / 1e9),
            "ended_at": iso(row["end_ns"] / 1e9),
            "start_tick": row["start_tick"],
            "end_tick": row["tick"],
            "simulated_seconds": row["simulated_seconds"],
            "duration_steps": a.get("duration_steps"),
            "frame": row.get("frame"),
            "feedback": json.dumps((row.get("response") or {}).get("execution_feedback")),
        }
        for arm in ("left_arm", "right_arm"):
            cmd = a.get(arm, {})
            entry[arm + "_reference_frame"] = cmd.get("reference_frame", default_frame)
            entry[arm + "_gripper_target_m"] = cmd.get("gripper_target")
            for key, unit in [("translation_delta", "m"), ("rotation_delta", "rad")]:
                for axis, value in zip("xyz", cmd.get(key, [])):
                    entry[f"{arm}_{key}_{axis}_{unit}"] = value
        entry.update({"base_" + k: v for k, v in a.get("base", {}).items()})
        commands.append(entry)
    csv_table(sim.parent / "actions.csv", commands)
    return n, len(commands)


def map_simulation_time(timeline, sim, hz):
    """Retain wall ordering, and seek each event to the last completed episode tick."""
    steps = rows(sim / "ticks.jsonl")
    step = next(steps, None)
    tick = 0
    for event in timeline:
        wall = round(unix(event["time"]) * 1_000_000_000)
        while step and step["timestamp_ns"] <= wall:
            tick = step["tick"]
            step = next(steps, None)
        event["tick"] = tick
        event["sim_seconds"] = tick / hz


def recover_recording(sim, hz):
    """Use the recorded prefix after a hard simulator exit. Never supply a verdict."""
    if type(hz) is not int or hz <= 0:
        return {}
    if any(not (sim / name).is_file() for name in ("ticks.jsonl", "frames.jsonl", "requests.jsonl")):
        return {}
    last = None
    for tick, row in enumerate(rows(sim / "ticks.jsonl")):
        if row["tick"] != tick or row["simulated_seconds"] != tick / hz:
            return {}
        last = row
    if last is None:
        return {}
    sources = Counter(row["source"] for row in rows(sim / "frames.jsonl"))
    recovered = {
        "complete": False,
        "recovered": True,
        "physics_hz": hz,
        "ticks": last["tick"],
        "last_action_started": last.get("action_id"),
        "last_simulated_seconds": last["simulated_seconds"],
        "frames": sum(sources.values()),
        "public_frames": sources["public"],
        "internal_frames": sources["internal"],
        "requests": sum(1 for _ in rows(sim / "requests.jsonl")),
    }
    if last.get("solver_hz"):
        steps = last["solver_step"]
        count = 0
        for count, sample in enumerate(rows(sim / "solver.jsonl"), 1):
            steps = max(steps, sample["solver_step"])
        recovered.update(solver_hz=last["solver_hz"], solver_steps=steps, solver_rows=count)
    return recovered


def execution_failure(out, exit_info, trial=None):
    """Keep interruptions and broken camera inputs separate from a valid zero."""
    markers = [out / "simulator/failure.json"]
    if trial:
        markers.append(trial / "artifacts/simulator/failure.json")
    for path in markers:
        if path.exists():
            try:
                marker = load(path)
            except (OSError, ValueError):
                return "unreadable_simulator_failure"
            if isinstance(marker, dict) and isinstance(marker.get("reason"), str) and marker["reason"]:
                return marker["reason"]
            return "simulator_failed"
    if exit_info.get("simulator_failure"):
        return "simulator_failed"
    if exit_info.get("interrupted_by"):
        return "interrupted"
    if exit_info.get("launch_error"):
        return "launch_failed"
    # Older packages could accept a grey or incomplete scene as valid.
    log = out / "simulator.log"
    if log.is_file():
        with log.open("rb") as f:
            for line in f:
                if b"[Error] [omni.rtx]" in line and (
                    b"ERROR_OUT_OF_DEVICE_MEMORY" in line or b"Out of GPU memory" in line
                ):
                    return "gpu_memory_exhausted"
                if b"[Error] [omni.usd] HydraEngine::render failed" in line:
                    return "rendering_failed"
    return None


def _incomplete(out, info, exit_info, result_path):
    """An aborted startup can lack both a Harbor result and an agent clock."""
    if not exit_info:
        print("No final trial data yet. See", out / "harbor.log")
        return 1
    reason = execution_failure(out, exit_info, result_path.parent if result_path else None)
    reason = reason or ("agent_did_not_start" if result_path else "missing_trial_result")
    links = {
        name: name
        for name in ("run.json", "exit.json", "harbor.log", "simulator.log", "simulator/failure.json")
        if (out / name).is_file()
    }
    if result_path:
        links["Harbor result"] = str(result_path.relative_to(out))
    summary = dict(
        task=info["task"],
        model=info["model"],
        seed=info.get("seed"),
        budget_seconds=info["agent_seconds"],
        status="unscored",
        reward=None,
        valid_run=False,
        score_eligible=False,
        reason=reason,
        errors=[exit_info.get("launch_error") or reason, *exit_info.get("cleanup_errors", [])],
        links=links,
    )
    return _publish(out, summary)


def finish(out, *, reuse_videos=False):
    out = Path(out).resolve()
    info = load(out / "run.json")
    job = out / "harbor" / info["name"]
    exit_info = load(out / "exit.json")
    result_path = next(job.glob("*/result.json"), None)
    if not result_path:
        return _incomplete(out, info, exit_info, None)
    trial = result_path.parent
    r = load(result_path)
    agent = r.get("agent_execution") or {}
    if not agent.get("started_at") or not agent.get("finished_at"):
        return _incomplete(out, info, exit_info, result_path)
    start = unix(agent["started_at"])
    end = min(start + info["agent_seconds"], unix(agent["finished_at"]))
    timeline = []

    def event(stamp, kind, title, path):
        timeline.append(
            dict(
                time=iso(stamp),
                seconds=round(stamp - start, 6),
                kind=kind,
                title=title,
                path=str(path.relative_to(out)) if path.is_file() else None,
            )
        )

    errors = list(exit_info.get("cleanup_errors", []))
    failure = execution_failure(out, exit_info, trial)
    if failure:
        errors.append("Evaluation interrupted by " + failure)
    exc = (r.get("exception_info") or {}).get("exception_type")
    if exc and exc != "AgentTimeoutError":
        errors.append("Harbor reported " + exc)
        failure = failure or "harbor_error"
    requests, reason_count = model_evidence(out, event)
    if not any(
        row["path"] == "/v1/responses"
        and row["status"] == 200
        and row["response_status"] == "completed"
        and row["model"] == info["model"]
        for row in requests
    ):
        errors.append("No completed model inference recorded")
        failure = failure or "no_model_response"
    tool_count, msg_count, usage, missing = agent_evidence(out, trial, event)
    if not usage:
        errors.append("Missing native session usage")
    trajectory = trial / "agent/trajectory.json"
    if not trajectory.is_file():
        errors.append("Missing Harbor trajectory")
    native = trial / "artifacts/simulator"
    result = load(native / "result.json")
    sim = out / "simulator"
    rec = load(sim / "recording.json")
    manifest = load(native / "run.json")
    reward = ((r.get("verifier_result") or {}).get("rewards") or {}).get("reward")
    if reward is None:
        errors.append("No Harbor reward")
        failure = failure or "missing_reward"
    videos = {}
    if info["workshop"]:
        n, actions = simulation_evidence(sim, event, info.get("arm_reference_frame_default", "world"))
        if not rec:
            backend = manifest.get("backend", {})
            rec = recover_recording(
                sim,
                backend.get("episode_tick_hz")
                or info.get("episode_tick_hz")
                or backend.get("physics_hz"),
            )
            if rec:
                rec["actions_with_response"] = actions
                rec["simulator_exit_code"] = load(native / "exit.json").get("exit_code")
                (sim / "recovery.json").write_text(json.dumps(rec, indent=2) + "\n")
                errors.append(
                    "Playback recovered through the last saved physics tick after simulator exit"
                )
        if not result.get("valid_run") or reward != load(native / "reward.json").get("reward"):
            errors.append("Simulator result is invalid or reward disagrees")
            failure = failure or "invalid_simulator_result"
        if (
            not rec.get("complete")
            or n != rec.get("requests")
            or actions != result.get("actions")
            or not (sim / "ticks.jsonl").exists()
        ):
            errors.append("Incomplete simulator recording")
        if reuse_videos:
            videos = load(sim / "videos/index.json")
        if (
            videos.get("clock") != "simulation"
            or not videos.get("complete")
            or videos.get("ticks") != rec.get("ticks")
            or videos.get("physics_hz") != rec.get("physics_hz")
            or videos.get("cameras") != info["cameras"]
        ):
            videos = encode(sim, info["cameras"], recovered_clock=rec if rec.get("recovered") else None)
        if not videos.get("complete"):
            errors.append("Video checks failed. See simulator/videos/index.json")
        audit = verify(sim, result, rec, videos)
        (out / "audit.json").write_text(json.dumps(audit, indent=2) + "\n")
        if not audit["complete"]:
            errors.append("Evidence audit failed. See audit.json")
    timeline.sort(key=lambda row: row["time"])
    if rec.get("physics_hz"):
        map_simulation_time(timeline, sim, rec["physics_hz"])
    save_rows(out / "timeline.jsonl", timeline)
    files = {
        "Run settings": out / "run.json",
        "Launcher exit": out / "exit.json",
        "Simulator failure": sim / "failure.json",
        "Evidence checks": out / "audit.json",
        "Timeline": out / "timeline.jsonl",
        "Model requests": out / "model-requests.csv",
        "Provider events": out / "inference/provider/index.jsonl",
        "Reasoning returned by provider": out / "reasoning.jsonl",
        "Agent messages": out / "messages.jsonl",
        "Tool calls and results": out / "tools.jsonl",
        "Token usage": out / "usage.jsonl",
        "Robot commands": out / "actions.csv",
        "Robot HTTP exchanges": sim / "requests.jsonl",
        "Episode ticks": sim / "ticks.jsonl",
        "Intermediate physics steps": sim / "solver.jsonl",
        "Recording details": sim / "recording.json",
        "Partial recording recovery": sim / "recovery.json",
        "Frame index": sim / "frames.jsonl",
        "Video index": sim / "videos/index.json",
        "Simulator log": out / "simulator.log",
        "Native result": native / "result.json",
        "Harbor result": result_path,
        "Trajectory": trajectory,
        "Codex progress": trial / "agent/codex.txt",
        "Verifier": trial / "verifier/reward.json",
        "Harbor log": out / "harbor.log",
    }
    session = next((trial / "agent/sessions").rglob("*.jsonl"), None)
    if session:
        files["Native session"] = session
    for key, subdir in (
        ("Agent workspace", trial / "artifacts/workspace"),
        ("Simulator evidence", native),
    ):
        if subdir.is_dir():
            files[key] = subdir
    last_frame = None
    for row in rows(sim / "frames.jsonl"):
        last_frame = row
    if last_frame:
        for name, relpath in last_frame["cameras"].items():
            files["Final view · " + name.replace("_", " ")] = sim / relpath
    summary = dict(
        task=info["task"],
        version=info["version"],
        seed=info["seed"],
        model=info["model"],
        effort=info["effort"],
        started_at=iso(start),
        ended_at=iso(end),
        agent_seconds=round(end - start, 6),
        budget_seconds=info["agent_seconds"],
        status="unscored" if failure else result.get("status", "completed"),
        valid_run=False if failure else result.get("valid_run"),
        score_eligible=not failure,
        reward=None if failure else reward,
        harbor_reward=reward,
        native_valid_run=result.get("valid_run"),
        completed=result.get("completed_components", result.get("completed_checks")),
        target=manifest.get("backend", {}).get("scene_counts", {}).get("installed_inventory"),
        actions=result.get("actions", rec.get("actions_with_response")),
        rejected=result.get("rejected_actions"),
        sim_seconds=result.get("simulated_seconds", rec.get("last_simulated_seconds")),
        ticks=rec.get("ticks"),
        episode_tick_hz=rec.get("physics_hz"),
        solver_hz=rec.get("solver_hz", manifest.get("backend", {}).get("physics_hz")),
        solver_steps=rec.get("solver_steps"),
        solve_articulation_contact_last=manifest.get("solve_articulation_contact_last"),
        frames=rec.get("frames"),
        requests=rec.get("requests"),
        model_requests=len(requests),
        model_states=dict(Counter(x["response_status"] or x["state"] for x in requests)),
        reasoning_records=reason_count,
        input_tokens=usage.get("input_tokens"),
        cached_tokens=usage.get("cached_input_tokens"),
        output_tokens=usage.get("output_tokens"),
        reasoning_tokens=usage.get("reasoning_output_tokens"),
        cost_usd=(r.get("agent_result") or {}).get("cost_usd"),
        tool_calls=tool_count,
        messages=msg_count,
        unreturned_tool_calls=missing,
        total_tokens=usage.get("total_tokens"),
        harbor_usage={
            k: v
            for k, v in (r.get("agent_result") or {}).items()
            if k in ("n_input_tokens", "n_output_tokens", "n_cache_tokens")
        },
        public_frames=rec.get("public_frames"),
        intermediate_frames=rec.get("internal_frames"),
        simulator_wall_seconds=result.get("wall_clock_seconds"),
        benchmark_release_validated=manifest.get("release_validated"),
        videos=videos.get("file_count", 0),
        video_clock=videos.get("clock"),
        video_fps=videos.get("fps"),
        video_seconds=videos.get("encoded_duration_seconds", videos.get("duration_seconds")),
        cameras=info["cameras"],
        exception=exc,
        reason=failure or result.get("termination_reason"),
        native_reason=result.get("termination_reason"),
        errors=errors,
        links={k: str(p.relative_to(out)) for k, p in files.items() if p.exists()},
    )
    return _publish(out, summary)


def _publish(out, summary):
    (out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary, indent=2), flush=True)
    from recorder.viewer import build

    build(out, summary)
    update_index(out)
    return int(bool(summary["errors"]))


if __name__ == "__main__":
    sys.exit(finish(sys.argv[1], reuse_videos="--reuse-videos" in sys.argv[2:]))
