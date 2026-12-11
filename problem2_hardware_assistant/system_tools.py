import json
import os
import platform
import re
import shutil
import subprocess
from typing import Any, Dict, List

# Automatically enable realistic Linux mock outputs when running on non-Linux (e.g., Windows)
# or when explicitly forced via HARDWARE_MOCK=1. On Linux, real read-only commands run by default.
USE_MOCK_LINUX = (platform.system() != "Linux") or (os.getenv("HARDWARE_MOCK") == "1")


def _run_safe_command(cmd: List[str], timeout: int = 5) -> Dict[str, Any]:
    """
    Executes a strictly allow-listed read-only command with shell=False.
    Never passes user strings directly to a shell.
    """
    binary = cmd[0]
    if shutil.which(binary) is None:
        return {
            "ok": False,
            "error_type": "missing_binary",
            "message": f"Command '{binary}' is not installed on this system.",
            "stdout": "",
        }

    try:
        proc = subprocess.run(
            cmd,
            shell=False,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        stderr_lower = proc.stderr.lower()
        if proc.returncode != 0 and ("permission denied" in stderr_lower or "operation not permitted" in stderr_lower):
            return {
                "ok": False,
                "error_type": "permission_denied",
                "message": f"'{ ' '.join(cmd) }' requires elevated privileges (root/sudo).",
                "stdout": proc.stdout,
            }
        if proc.returncode != 0:
            return {
                "ok": False,
                "error_type": "command_failed",
                "message": proc.stderr.strip() or f"Exited with code {proc.returncode}",
                "stdout": proc.stdout,
            }
        return {"ok": True, "stdout": proc.stdout}
    except subprocess.TimeoutExpired:
        return {"ok": False, "error_type": "timeout", "message": f"Command '{binary}' timed out.", "stdout": ""}
    except Exception as exc:
        return {"ok": False, "error_type": "unexpected_error", "message": str(exc), "stdout": ""}


# --- Tool 1: CPU & Motherboard Information ---

def get_cpu_info() -> Dict[str, Any]:
    """Retrieves CPU model, architecture, physical cores, logical threads, and frequency."""
    if USE_MOCK_LINUX:
        return {
            "source": "mock_linux (lscpu)",
            "model_name": "13th Gen Intel(R) Core(TM) i7-1360P",
            "architecture": "x86_64",
            "physical_cores": 12,
            "logical_threads": 16,
            "max_mhz": "5000.0000",
        }

    res = _run_safe_command(["lscpu", "-J"])
    if res["ok"]:
        try:
            data = json.loads(res["stdout"])
            fields = {item["field"].rstrip(":"): item["data"] for item in data.get("lscpu", [])}
            return {
                "source": "lscpu -J",
                "model_name": fields.get("Model name", "Unknown"),
                "architecture": fields.get("Architecture", "Unknown"),
                "logical_threads": fields.get("CPU(s)", "Unknown"),
                "cores_per_socket": fields.get("Core(s) per socket", "Unknown"),
                "sockets": fields.get("Socket(s)", "Unknown"),
                "max_mhz": fields.get("CPU max MHz", "Unknown"),
            }
        except Exception:
            pass

    # Fallback: read /proc/cpuinfo safely
    if os.path.exists("/proc/cpuinfo"):
        with open("/proc/cpuinfo", "r", encoding="utf-8", errors="ignore") as f:
            text = f.read()
        models = re.findall(r"model name\s*:\s*(.+)", text)
        return {
            "source": "/proc/cpuinfo",
            "model_name": models[0].strip() if models else "Unknown",
            "logical_threads": len(models) if models else "Unknown",
        }

    return {"error": "Unable to determine CPU details."}


# --- Tool 2: Memory & RAM Upgrade Capacity ---

def get_memory_info(simulate_no_sudo: bool = False) -> Dict[str, Any]:
    """
    Retrieves installed RAM, available RAM, physical DIMM slots, and max supported capacity.
    Handles non-root permission limits on dmidecode gracefully without guessing.
    """
    if USE_MOCK_LINUX:
        base_mem = {
            "source": "mock_linux (/proc/meminfo)",
            "total_ram_gb": 16.0,
            "available_ram_gb": 9.4,
            "memory_type": "DDR5",
            "speed_mts": 4800,
        }
        if simulate_no_sudo:
            base_mem.update({
                "slots_total": None,
                "slots_used": None,
                "max_supported_ram_gb": None,
                "upgrade_status": "unknown_requires_sudo",
                "note": (
                    "SMBIOS/DMI memory slot table (/dev/mem) requires root privileges ('sudo dmidecode -t memory'). "
                    "Cannot verify empty SO-DIMM slots or soldered vs. replaceable RAM without elevated access."
                ),
            })
        else:
            base_mem.update({
                "slots_total": 2,
                "slots_used": 1,
                "slots_free": 1,
                "installed_modules": ["Slot 1: 16 GB DDR5-4800 SO-DIMM", "Slot 2: Empty"],
                "max_supported_ram_gb": 64,
                "max_addable_ram_gb": 48,
                "upgrade_status": "upgradable",
            })
        return base_mem

    result: Dict[str, Any] = {"source": "/proc/meminfo"}
    if os.path.exists("/proc/meminfo"):
        with open("/proc/meminfo", "r", encoding="utf-8") as f:
            meminfo = f.read()
        total_kb = re.search(r"MemTotal:\s+(\d+)\s+kB", meminfo)
        avail_kb = re.search(r"MemAvailable:\s+(\d+)\s+kB", meminfo)
        if total_kb:
            result["total_ram_gb"] = round(int(total_kb.group(1)) / (1024 * 1024), 2)
        if avail_kb:
            result["available_ram_gb"] = round(int(avail_kb.group(1)) / (1024 * 1024), 2)

    # Attempt dmidecode -t memory for physical slot count and max capacity
    dmi = _run_safe_command(["dmidecode", "-t", "memory"])
    if not dmi["ok"]:
        result["slots_total"] = None
        result["max_supported_ram_gb"] = None
        result["upgrade_status"] = f"unknown_{dmi['error_type']}"
        result["note"] = (
            f"{dmi['message']} Physical slot count and maximum supported RAM cannot be determined "
            "without running 'sudo dmidecode -t memory' or checking the laptop manufacturer's hardware manual."
        )
        return result

    stdout = dmi["stdout"]
    max_cap_match = re.search(r"Maximum Capacity:\s+(\d+)\s+(GB|MB|TB)", stdout)
    devices = re.findall(r"Memory Device\n(.*?)(?=\n\n|\Z)", stdout, re.DOTALL)
    installed = []
    empty_slots = 0
    for dev in devices:
        size_m = re.search(r"Size:\s+(.+)", dev)
        type_m = re.search(r"Type:\s+(.+)", dev)
        speed_m = re.search(r"Speed:\s+(.+)", dev)
        size_val = size_m.group(1).strip() if size_m else "Unknown"
        if "No Module Installed" in size_val:
            empty_slots += 1
        else:
            installed.append(
                f"{size_val} ({type_m.group(1).strip() if type_m else 'Unknown'}, "
                f"{speed_m.group(1).strip() if speed_m else 'Unknown'})"
            )

    result["slots_total"] = len(devices)
    result["slots_used"] = len(installed)
    result["slots_free"] = empty_slots
    result["installed_modules"] = installed
    if max_cap_match:
        val = int(max_cap_match.group(1))
        unit = max_cap_match.group(2)
        result["max_supported_ram_gb"] = val * 1024 if unit == "TB" else (val // 1024 if unit == "MB" else val)
    return result


# --- Tool 3: Storage Drives & NVMe Detection ---

def get_storage_info() -> Dict[str, Any]:
    """Lists physical block devices, sizes, transport protocol (NVMe, SATA, USB), and rotational status."""
    if USE_MOCK_LINUX:
        return {
            "source": "mock_linux (lsblk -J)",
            "drives": [
                {
                    "name": "nvme0n1",
                    "model": "Samsung SSD 980 PRO 1TB",
                    "size": "931.5G",
                    "transport": "nvme",
                    "is_ssd": True,
                    "is_nvme": True,
                }
            ],
        }

    res = _run_safe_command(["lsblk", "-J", "-d", "-o", "NAME,MODEL,SIZE,ROTA,TRAN,TYPE"])
    if not res["ok"]:
        return {"error": res["message"]}

    try:
        data = json.loads(res["stdout"])
        drives = []
        for dev in data.get("blockdevices", []):
            if dev.get("type") != "disk":
                continue
            tran = (dev.get("tran") or "").lower()
            name = dev.get("name") or ""
            is_nvme = tran == "nvme" or name.startswith("nvme")
            rota = str(dev.get("rota")) in ("1", "True", "true")
            drives.append({
                "name": name,
                "model": (dev.get("model") or "Unknown").strip(),
                "size": dev.get("size") or "Unknown",
                "transport": tran or ("nvme" if is_nvme else "unknown"),
                "is_ssd": not rota,
                "is_nvme": is_nvme,
            })
        return {"source": "lsblk -J", "drives": drives}
    except Exception as exc:
        return {"error": f"Failed to parse lsblk output: {exc}"}


# --- Tool 4: GPU & PCI Devices ---

def get_gpu_info() -> Dict[str, Any]:
    """Detects integrated and discrete GPUs via lspci."""
    if USE_MOCK_LINUX:
        return {
            "source": "mock_linux (lspci)",
            "gpus": [
                "00:02.0 VGA compatible controller: Intel Corporation Raptor Lake-P [Iris Xe Graphics] (rev 04)",
                "01:00.0 3D controller: NVIDIA Corporation AD107M [GeForce RTX 4060 Max-Q / Mobile] (rev a1)",
            ],
        }

    res = _run_safe_command(["lspci"])
    if not res["ok"]:
        return {"error": res["message"]}

    gpus = [
        line.strip()
        for line in res["stdout"].splitlines()
        if any(k in line.lower() for k in ("vga compatible controller", "3d controller", "display controller"))
    ]
    return {"source": "lspci", "gpus": gpus}


# --- Tool Registry & OpenAI-Compatible Tool Schemas ---

TOOL_DISPATCH = {
    "get_cpu_info": get_cpu_info,
    "get_memory_info": get_memory_info,
    "get_storage_info": get_storage_info,
    "get_gpu_info": get_gpu_info,
}

TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "get_cpu_info",
            "description": "Inspect the laptop's CPU model, architecture, physical cores, logical threads, and clock speed.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_memory_info",
            "description": "Inspect installed RAM, available RAM, physical SO-DIMM slots, and maximum upgradable RAM capacity.",
            "parameters": {
                "type": "object",
                "properties": {
                    "simulate_no_sudo": {
                        "type": "boolean",
                        "description": "Optional flag to simulate running without sudo privileges.",
                    }
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_storage_info",
            "description": "Inspect storage drives, disk sizes, SSD vs HDD status, and whether drives use NVMe or SATA.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_gpu_info",
            "description": "Inspect integrated and discrete graphics cards (GPUs) on the system.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
]