import ctypes
import os
import platform
import shutil
import socket
import sys
from datetime import datetime, timezone
from pathlib import Path

import psutil


IDLE_TIMEOUT_MS = 60_000


class _LastInputInfo(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]


def foreground_application():
    if sys.platform != "win32":
        return None

    user32 = ctypes.windll.user32
    user32.GetLastInputInfo.argtypes = [ctypes.POINTER(_LastInputInfo)]
    user32.GetLastInputInfo.restype = ctypes.c_bool
    user32.GetForegroundWindow.restype = ctypes.c_void_p
    user32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
    user32.GetWindowThreadProcessId.restype = ctypes.c_ulong
    last_input = _LastInputInfo()
    last_input.cbSize = ctypes.sizeof(_LastInputInfo)
    if not user32.GetLastInputInfo(ctypes.byref(last_input)):
        return None

    kernel32 = ctypes.windll.kernel32
    kernel32.GetTickCount.restype = ctypes.c_uint
    idle_ms = (kernel32.GetTickCount() - last_input.dwTime) & 0xFFFFFFFF
    if idle_ms >= IDLE_TIMEOUT_MS:
        return None

    window = user32.GetForegroundWindow()
    if not window:
        return None

    process_id = ctypes.c_ulong()
    if not user32.GetWindowThreadProcessId(window, ctypes.byref(process_id)):
        return None
    if process_id.value == os.getpid():
        return "Laptop Usage Tracker"

    try:
        return psutil.Process(process_id.value).name()
    except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
        return None


def sample_system_metrics():
    memory = psutil.virtual_memory()
    battery = psutil.sensors_battery()
    disk_root = os.environ.get("SystemDrive", "C:") + "\\"
    disk = shutil.disk_usage(Path(disk_root))
    network = psutil.net_io_counters()

    return {
        "sampled_at": datetime.now(timezone.utc),
        "cpu_percent": psutil.cpu_percent(interval=None),
        "memory_percent": memory.percent,
        "memory_used_bytes": memory.used,
        "memory_total_bytes": memory.total,
        "battery_percent": battery.percent if battery else None,
        "battery_plugged": battery.power_plugged if battery else None,
        "disk_used_bytes": disk.used,
        "disk_total_bytes": disk.total,
        "network_sent_total": network.bytes_sent if network else 0,
        "network_received_total": network.bytes_recv if network else 0,
    }


def device_details():
    return {
        "device_id": socket.gethostname(),
        "hostname": socket.gethostname(),
        "os_name": platform.system(),
        "os_release": platform.release(),
        "os_version": platform.version(),
        "processor": platform.processor() or platform.machine(),
    }
