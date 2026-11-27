"""Merge and validate runtime settings without importing hardware dependencies."""

from pathlib import Path
import tomllib


def _merge(values: dict, overlay: dict, section: str = "") -> None:
    for name, new_value in overlay.items():
        key = f"{section}.{name}" if section else name
        if name not in values:
            raise ValueError(f"Unknown setting: {key}")
        old_value = values[name]
        if type(new_value) is not type(old_value):
            raise ValueError(f"Wrong value type: {key}")
        if isinstance(old_value, dict):
            _merge(old_value, new_value, key)
        else:
            values[name] = new_value


def load_config(defaults: Path, *overlays: Path) -> dict:
    """Read the complete default profile followed by ordered TOML overlays."""
    with defaults.open("rb") as source:
        config = tomllib.load(source)
    for overlay in overlays:
        with overlay.open("rb") as source:
            _merge(config, tomllib.load(source))
    validate_config(config)
    return config


def validate_config(config: dict) -> None:
    """Validate supported profile combinations and Day 0 setting ranges."""
    runtime = config["runtime"]
    camera = config["camera"]
    stabilization = config["stabilization"]
    imu = config["imu"]
    warp = config["warp"]
    encode = config["encode"]

    if runtime["mode"] not in {"offline", "synthetic", "hardware"}:
        raise ValueError("Unsupported runtime mode")
    if min(camera["width"], camera["height"], camera["target_fps"]) <= 0:
        raise ValueError("Camera dimensions and target frame rate must be positive")
    if stabilization["motion_model"] != "rotation_only":
        raise ValueError("Only the rotation-only motion model is supported")
    if stabilization["smoothing"] != "fixed_lookahead":
        raise ValueError("Only fixed-lookahead smoothing is supported")
    if not 0 <= stabilization["lookahead_frames"] < runtime["frame_queue_capacity"]:
        raise ValueError("Queue must hold the current frame and all lookahead frames")
    if not 0.0 <= stabilization["strength"] <= 1.0:
        raise ValueError("Smoothing strength must be between zero and one")
    if not 1.0 <= stabilization["crop_zoom"] < float("inf"):
        raise ValueError("Crop zoom must be finite and at least one")
    if stabilization["invalid_region"] != "black":
        raise ValueError("Unsupported invalid-region policy")
    if runtime["on_queue_full"] not in {"drop_newest", "abort"}:
        raise ValueError("Unsupported queue overflow policy")

    buses = {"unset": "unset", "mpu6050": "i2c", "icm42688p": "spi"}
    if buses.get(imu["driver"]) != imu["bus"]:
        raise ValueError("IMU driver and bus do not match")
    if imu["driver"] == "unset":
        if imu["target_hz"] != 0:
            raise ValueError("Unselected IMU must have a zero target rate")
    elif imu["target_hz"] <= 0:
        raise ValueError("Selected IMU must have a positive target rate")

    if warp["backend"] not in {"cpu_reference", "egl_gles"}:
        raise ValueError("Unsupported warp backend")
    if warp["allow_fallback"]:
        raise ValueError("Silent backend fallback is disabled")
    if encode["codec"] != "h264" or encode["bitrate_bps"] <= 0:
        raise ValueError("Encoding requires H.264 and a positive bitrate")
    if encode["backend"] not in {"disabled", "host_software", "v4l2_m2m"}:
        raise ValueError("Unsupported encoder backend")
    if runtime["mode"] == "hardware":
        if warp["backend"] != "egl_gles" or encode["backend"] != "v4l2_m2m":
            raise ValueError("Hardware profile requires EGL/GLES and hardware H.264")
        if not config["calibration"]["require_measured"]:
            raise ValueError("Hardware profile must require measured calibration")
    elif warp["backend"] != "cpu_reference" or encode["backend"] == "v4l2_m2m":
        raise ValueError("Host profiles use the CPU reference backend and host-only encoding")
    if not config["calibration"]["file"].strip():
        raise ValueError("A calibration file path is required")
