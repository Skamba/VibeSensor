from __future__ import annotations

import argparse
import asyncio
import contextlib
import subprocess
import sys
from collections.abc import Coroutine
from pathlib import Path
from typing import Any

from vibesensor.simulator.commands import (
    apply_engine_order_scenario,
    apply_one_wheel_mild_scenario,
    apply_road_fixed_scenario,
    choose_default_profile,
)
from vibesensor.simulator.gps_feed import start_gps_feed
from vibesensor.simulator.profiles import DEFAULT_SPEED_KMH, SIMULATOR_CAR
from vibesensor.simulator.scripted_run import ScriptedDrive
from vibesensor.simulator.scripted_scenarios import SCRIPTED_SCENARIOS, apply_phase
from vibesensor.simulator.server_http import SimServer, maybe_start_server
from vibesensor.simulator.sim_runtime import (
    active_car_order_loop,
    auto_stop,
    command_loop,
    order_tones_summary,
    road_scene_loop,
    run_sensor,
)
from vibesensor.simulator.sim_sensor import SimSensor, make_sensor_id

ROOT = Path(__file__).resolve().parents[2]
_STATIC_SCENARIOS: tuple[str, ...] = ("road", "one-wheel-mild", "engine-order", "road-fixed")
# The server retries a refused gpsd connection every 2 s; the rest is headroom for a loaded host.
_GPS_FIX_TIMEOUT_S = 30.0


def _build_sensors(args: argparse.Namespace) -> list[SimSensor]:
    """The simulated sensors, in the starting state their scenario gives them."""
    names = [name.strip() for name in args.names.split(",") if name.strip()]
    names += [f"sim-{number}" for number in range(len(names) + 1, args.count + 1)]
    sensors = [
        SimSensor(
            name=names[i],
            sensor_id=make_sensor_id(i + 1),
            control_port=0,  # run_sensor binds a free port and announces it
            sample_rate_hz=args.sample_rate_hz,
            frame_samples=args.frame_samples,
            server_host=args.server_host,
            server_data_port=args.server_data_port,
            server_control_port=args.server_control_port,
            profile_name=choose_default_profile(i),
            noise_floor_std=args.sensor_noise_floor,
        )
        for i in range(args.count)
    ]
    if args.scenario == "one-wheel-mild":
        apply_one_wheel_mild_scenario(sensors, args.fault_wheel)
    elif args.scenario == "engine-order":
        apply_engine_order_scenario(sensors)
    elif args.scenario == "road-fixed":
        apply_road_fixed_scenario(sensors)
    elif args.scenario in SCRIPTED_SCENARIOS:
        first_phase = SCRIPTED_SCENARIOS[args.scenario].phases[0]
        apply_phase(sensors, args.scenario, first_phase)
        for sensor in sensors:
            sensor.current_speed_kmh = first_phase.speed_start_kmh
        return sensors
    if args.speed_kmh > 0.0:
        for sensor in sensors:
            sensor.current_speed_kmh = args.speed_kmh
    return sensors


def _print_start(args: argparse.Namespace, sensors: list[SimSensor], server: SimServer) -> None:
    print(
        f"Starting {len(sensors)} simulated sensors -> "
        f"{args.server_host}:{args.server_data_port} (open {server.url('/')}) "
        f"rate={args.sample_rate_hz}Hz frame={args.frame_samples} samples "
        f"({args.sample_rate_hz / max(1, args.frame_samples):.2f} fps)"
    )
    print(f"Default order tones: {order_tones_summary(SIMULATOR_CAR)}")
    print("\n".join(sensor.summary() for sensor in sensors))
    if args.scenario in SCRIPTED_SCENARIOS:
        print(f"[scenario] scripted={args.scenario} (complex speed/profile timeline enabled)")
    elif args.scenario != "road" or args.no_road_scene:
        print(
            f"[scenario] fixed={args.scenario} fault_wheel={args.fault_wheel} "
            "(no road-scene randomization)"
        )


async def _tell_server_the_speed(
    args: argparse.Namespace,
    sensors: list[SimSensor],
    server: SimServer,
    stop_event: asyncio.Event,
) -> asyncio.Server | None:
    """Have the server read the simulated speed; returns the GPS receiver reporting it, if any."""
    scripted = args.scenario in SCRIPTED_SCENARIOS
    if not scripted and args.speed_kmh <= 0.0:
        return None  # The server keeps the speed it has.
    if args.gps_port <= 0:
        if not scripted:  # A scripted drive types its own changing speed in.
            applied = server.type_in_speed(args.speed_kmh)
            shown_kmh = args.speed_kmh if applied is None else applied
            print(f"Applied server speed override: {shown_kmh:.1f} km/h")
        return None
    receiver = await start_gps_feed(sensors, args.gps_host, args.gps_port, stop_event)
    try:
        await asyncio.to_thread(server.select_gps_speed)
        await asyncio.to_thread(server.wait_for_gps_speed, _GPS_FIX_TIMEOUT_S)
    except BaseException:
        receiver.close()
        raise
    print(f"Server reads the simulated GPS speed from port {args.gps_port}")
    return receiver


async def _simulate(args: argparse.Namespace, server: SimServer) -> None:
    sensors = _build_sensors(args)
    _print_start(args, sensors, server)
    stop_event = asyncio.Event()
    tasks: list[asyncio.Task[Any]] = []
    failures: list[BaseException] = []

    def stop_on_failure(task: asyncio.Task[Any]) -> None:
        # A sensor that cannot stream must end the run: carrying on with fewer
        # sensors than requested would pass for a sensor that never connected.
        if not task.cancelled() and (exc := task.exception()) is not None:
            failures.append(exc)
            stop_event.set()

    def spawn(coro: Coroutine[Any, Any, Any]) -> None:
        task = asyncio.create_task(coro)
        task.add_done_callback(stop_on_failure)
        tasks.append(task)

    gps_receiver: asyncio.Server | None = None
    try:
        gps_receiver = await _tell_server_the_speed(args, sensors, server, stop_event)
        if args.scenario in SCRIPTED_SCENARIOS:
            drive = ScriptedDrive(
                sensors,
                SCRIPTED_SCENARIOS[args.scenario],
                server,
                gps_feed=gps_receiver is not None,
            )
            spawn(drive.run(stop_event))
        elif args.scenario == "road" and not args.no_road_scene:
            spawn(road_scene_loop(sensors, stop_event))
        if not args.no_car_sync:
            spawn(active_car_order_loop(sensors, stop_event, server))
        for sensor in sensors:
            spawn(run_sensor(sensor, args.hello_interval, stop_event))
        if args.duration > 0:
            spawn(auto_stop(args.duration, stop_event))
        if args.interactive or (
            not args.no_interactive and args.duration <= 0 and sys.stdin.isatty()
        ):
            spawn(command_loop(sensors, stop_event))
        await stop_event.wait()
    finally:
        stop_event.set()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if gps_receiver is not None:
            gps_receiver.close()
    if failures:
        raise failures[0]


async def async_main(args: argparse.Namespace) -> None:
    server = SimServer(args.server_host, args.server_http_port, args.server_check_timeout)
    managed_server: subprocess.Popen[str] | None = None
    if not args.no_auto_server:
        managed_server = maybe_start_server(
            server,
            config_path=Path(args.server_config),
            start_timeout_s=args.server_start_timeout,
            repo_root=ROOT,
        )
    try:
        await _simulate(args, server)
    finally:
        if managed_server is not None:
            managed_server.terminate()
            try:
                managed_server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                managed_server.kill()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="VibeSensor UDP simulator",
        epilog=(
            "Scripted scenarios with temporary vibrations and speed sweeps:\n"
            + "\n".join(
                f"  {scenario.name}: {scenario.description}"
                for scenario in SCRIPTED_SCENARIOS.values()
            )
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--server-host", default="127.0.0.1")
    parser.add_argument("--server-data-port", type=int, default=9000)
    parser.add_argument("--server-control-port", type=int, default=9001)
    parser.add_argument("--count", type=int, default=5)
    parser.add_argument("--names", default="front-left,front-right,rear-left,rear-right,trunk")
    parser.add_argument("--sample-rate-hz", type=int, default=800)
    parser.add_argument("--frame-samples", type=int, default=200)
    parser.add_argument("--hello-interval", type=float, default=2.0)
    parser.add_argument(
        "--sensor-noise-floor",
        type=float,
        default=3.5,
        help="Per-sensor always-on broadband noise floor (raw sample units).",
    )
    parser.add_argument(
        "--duration", type=float, default=0.0, help="Optional run duration in seconds"
    )
    parser.add_argument(
        "--speed-kmh",
        type=float,
        default=DEFAULT_SPEED_KMH,
        help=(
            "Simulated car speed (km/h); typed into the server as a manual speed "
            "unless --gps-port reports it. 0 leaves the server speed alone"
        ),
    )
    parser.add_argument(
        "--gps-port",
        type=int,
        default=0,
        help=(
            "Report the simulated speed as a GPS receiver (gpsd protocol) on this port "
            "and switch the server to GPS speed; point the server's gps.gpsd_port here"
        ),
    )
    parser.add_argument("--gps-host", default="127.0.0.1", help="Address for --gps-port")
    parser.add_argument(
        "--scenario",
        choices=(*_STATIC_SCENARIOS, *SCRIPTED_SCENARIOS),
        default="road",
        help=(
            "Simulation scenario: random road scene, deterministic mild "
            "single-wheel fault, deterministic engine-order excitation, "
            "fault-free road baseline, or one of the scripted multi-phase runs"
        ),
    )
    parser.add_argument(
        "--fault-wheel",
        default="front-right",
        help="Sensor name to apply the mild wheel fault to when --scenario one-wheel-mild",
    )
    parser.add_argument("--interactive", action="store_true", help="Force interactive command mode")
    parser.add_argument(
        "--no-interactive", action="store_true", help="Disable interactive command mode"
    )
    parser.add_argument(
        "--no-road-scene",
        action="store_true",
        help="Disable the road-scene randomization loop (for scripted/deterministic runs)",
    )
    parser.add_argument(
        "--no-car-sync",
        action="store_true",
        help=(
            "Keep order tones on the default car profile instead of following the "
            "server's active car (tire size, final drive, gear)"
        ),
    )
    parser.add_argument(
        "--no-auto-server",
        action="store_true",
        help="Disable local server auto-start check",
    )
    parser.add_argument(
        "--server-http-port",
        type=int,
        default=8000,
        help="HTTP port for server health check",
    )
    parser.add_argument(
        "--server-config",
        default="apps/server/config.dev.yaml",
        help="Config path used when auto-starting server",
    )
    parser.add_argument(
        "--server-start-timeout",
        type=float,
        default=10.0,
        help="Seconds to wait for auto-started server readiness",
    )
    parser.add_argument(
        "--server-check-timeout",
        type=float,
        default=1.0,
        help="Per-check HTTP timeout in seconds",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(async_main(args))


if __name__ == "__main__":
    main()
