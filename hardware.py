"""Какую модель советовать этому компьютеру: память и видеокарта.

Используется при первом запуске, когда в Ollama ещё нет ни одной модели: Бина предлагает скачать подходящую.
"""
from __future__ import annotations

import os
import shutil
import subprocess


def ram_gb() -> float:
    """Оперативная память, ГБ (0 — не удалось узнать)."""
    if os.name == "nt":
        try:
            import ctypes

            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            st = MEMORYSTATUSEX()
            st.dwLength = ctypes.sizeof(st)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
                return st.ullTotalPhys / 2**30
        except (OSError, AttributeError):
            return 0.0
        return 0.0
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemTotal:"):
                    return int(line.split()[1]) / 2**20
    except OSError:
        pass
    return 0.0


def _vram_registry() -> float:
    """Видеопамять любой видеокарты (Intel Arc, AMD) из реестра Windows, ГБ."""
    if os.name != "nt":
        return 0.0
    try:
        import winreg
        root = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
        best = 0
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, root) as k:
            for i in range(32):
                try:
                    sub = winreg.EnumKey(k, i)
                except OSError:
                    break
                try:
                    with winreg.OpenKey(k, sub) as dev:
                        val, _ = winreg.QueryValueEx(dev, "HardwareInformation.qwMemorySize")
                        best = max(best, int(val))
                except (OSError, ValueError, TypeError):
                    continue
        return best / 2**30
    except OSError:
        return 0.0


def vram_gb() -> float:
    """Память видеокарты, ГБ: NVIDIA через nvidia-smi, иначе (Intel Arc, AMD) из реестра; 0 — не удалось узнать.

    nvidia-smi бывает и без карты NVIDIA (остался от старого драйвера) и тогда завершается ошибкой: смотрим реестр."""
    exe = shutil.which("nvidia-smi")
    if not exe:
        return _vram_registry()
    try:
        out = subprocess.run([exe, "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=10,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        found = max((float(x) for x in out.split() if x.replace(".", "", 1).isdigit()), default=0.0) / 1024
    except (OSError, subprocess.SubprocessError, ValueError):
        found = 0.0
    return found or _vram_registry()


# (модель, размер скачивания ГБ, пояснение)
CHOICES = {
    "qwen3:8b": (5.2, "видеокарта от 8 ГБ: быстрые и толковые ответы"),
    "qwen3:4b": (2.5, "без мощной видеокарты: лёгкая модель, работает на процессоре"),
    "qwen3:1.7b": (1.4, "мало памяти: самая лёгкая модель, ответы попроще"),
}


def recommend(ram: float | None = None, vram: float | None = None) -> dict:
    """{"model", "size_gb", "why", "ram", "vram"} для этого компьютера."""
    ram = ram_gb() if ram is None else ram
    vram = vram_gb() if vram is None else vram
    if vram >= 7.5:
        model = "qwen3:8b"
    elif vram >= 4.5 or ram >= 11 or ram == 0:
        model = "qwen3:4b"
    else:
        model = "qwen3:1.7b"
    size, why = CHOICES[model]
    return {"model": model, "size_gb": size, "why": why, "ram": round(ram, 1), "vram": round(vram, 1)}
