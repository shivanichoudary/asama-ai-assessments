import json
import os
from typing import Any, Dict, List

from openai import OpenAI

from system_tools import TOOL_DISPATCH, TOOL_SCHEMAS, USE_MOCK_LINUX

SYSTEM_PROMPT = """You are a precise, read-only Linux Hardware Q&A Assistant.
Rules:
1. NEVER guess or fabricate hardware specifications. Always invoke the provided inspection tools first.
2. If a tool returns 'unknown_requires_sudo' or missing fields (such as slot count or max RAM when dmidecode lacks root), explicitly state that you cannot determine that detail without root privileges ('sudo dmidecode -t memory') and explain what you DO know.
3. Keep answers clear, direct, and grounded strictly in tool outputs.
4. Maintain context across follow-up questions (e.g., "and what about the GPU?").
"""


class HardwareAssistant:
    def __init__(self, simulate_no_sudo: bool = False):
        self.simulate_no_sudo = simulate_no_sudo
        self.history: List[Dict[str, Any]] = [{"role": "system", "content": SYSTEM_PROMPT}]
        self.last_topic: str | None = None

        # Supports local Ollama (default) or any OpenAI-compatible API via env vars
        self.api_key = os.getenv("OPENAI_API_KEY", "ollama")
        self.base_url = os.getenv("LLM_BASE_URL", "http://localhost:11434/v1")
        self.model = os.getenv("LLM_MODEL", "llama3.1")
        self.client = OpenAI(api_key=self.api_key, base_url=self.base_url)

    def _execute_tool(self, name: str, args: Dict[str, Any]) -> Dict[str, Any]:
        if name not in TOOL_DISPATCH:
            return {"error": f"Tool '{name}' is not in the allow-list."}
        if name == "get_memory_info" and self.simulate_no_sudo:
            args = {**args, "simulate_no_sudo": True}
        return TOOL_DISPATCH[name](**args)

    def _fallback_answer(self, user_query: str) -> str:
        """
        Deterministic tool-calling & grounded synthesis fallback when no local Ollama
        or OpenAI API endpoint is reachable. Guarantees 100% offline functionality.
        """
        q = user_query.lower().strip()

        # Resolve short conversational follow-ups
        is_followup = any(p in q for p in ("what about", "and the", "how about", "also check", "and my"))
        target_tools: List[str] = []

        if any(w in q for w in ("ram", "memory", "dimm", "slot", "upgrade")):
            target_tools.append("get_memory_info")
            self.last_topic = "memory"
        if any(w in q for w in ("ssd", "nvme", "hdd", "disk", "storage", "drive")):
            target_tools.append("get_storage_info")
            self.last_topic = "storage"
        if any(w in q for w in ("gpu", "graphics", "nvidia", "amd", "radeon", "vga", "display")):
            target_tools.append("get_gpu_info")
            self.last_topic = "gpu"
        if any(w in q for w in ("cpu", "processor", "core", "thread", "intel", "ryzen")):
            target_tools.append("get_cpu_info")
            self.last_topic = "cpu"

        if not target_tools and is_followup and self.last_topic:
            fallback_map = {
                "memory": "get_memory_info",
                "storage": "get_storage_info",
                "gpu": "get_gpu_info",
                "cpu": "get_cpu_info",
            }
            target_tools.append(fallback_map[self.last_topic])

        if not target_tools:
            return (
                "I can inspect your CPU, RAM (and upgrade slots), storage drives (NVMe/SATA), and GPU. "
                "Try asking something like 'How much RAM do I have?' or 'Is my SSD NVMe?'"
            )

        responses = []
        for tool_name in target_tools:
            data = self._execute_tool(tool_name, {})

            if tool_name == "get_memory_info":
                total = data.get("total_ram_gb", "Unknown")
                avail = data.get("available_ram_gb", "Unknown")
                mtype = data.get("memory_type", "")
                speed = f"-{data['speed_mts']}" if data.get("speed_mts") else ""
                base = f"You have **{total} GB** of {mtype}{speed} RAM installed ({avail} GB currently available)."

                if data.get("slots_total") is not None:
                    free = data.get("slots_free", 0)
                    total_slots = data["slots_total"]
                    max_ram = data.get("max_supported_ram_gb")
                    addable = data.get("max_addable_ram_gb")
                    if free > 0 and max_ram:
                        base += (
                            f" Yes, you can add more RAM: **{free} of {total_slots} physical slots** are empty, "
                            f"and your board supports up to **{max_ram} GB** total (up to **{addable} GB** additional)."
                        )
                    elif free == 0:
                        base += f" All **{total_slots}** physical RAM slots are currently occupied (max supported: **{max_ram} GB**)."
                else:
                    base += (
                        " **I cannot confirm whether you can add more RAM or how many slots are free** because "
                        "SMBIOS memory tables require root privileges (`sudo dmidecode -t memory`)."
                    )
                responses.append(base)

            elif tool_name == "get_storage_info":
                if "error" in data:
                    responses.append(f"Unable to inspect storage: {data['error']}")
                else:
                    lines = []
                    for d in data.get("drives", []):
                        kind = "NVMe SSD" if d["is_nvme"] else ("SATA/Non-NVMe SSD" if d["is_ssd"] else "HDD")
                        lines.append(f"**{d['model']}** (`/dev/{d['name']}`, {d['size']}) — **{kind}** (`{d['transport']}`)")
                    responses.append("Detected storage drives:\n- " + "\n- ".join(lines) if lines else "No physical disks found.")

            elif tool_name == "get_gpu_info":
                if "error" in data:
                    responses.append(f"Unable to inspect GPU: {data['error']}")
                else:
                    gpus = data.get("gpus", [])
                    responses.append(
                        "Detected graphics hardware:\n- " + "\n- ".join(gpus)
                        if gpus
                        else "No GPU entries found in `lspci`."
                    )

            elif tool_name == "get_cpu_info":
                if "error" in data:
                    responses.append(f"Unable to inspect CPU: {data['error']}")
                else:
                    responses.append(
                        f"CPU: **{data.get('model_name')}** ({data.get('architecture')}, "
                        f"{data.get('physical_cores', data.get('cores_per_socket', '?'))} cores / "
                        f"{data.get('logical_threads')} threads)."
                    )

        return "\n\n".join(responses)

    def ask(self, user_query: str) -> str:
        self.history.append({"role": "user", "content": user_query})

        try:
            # Attempt live LLM tool-calling loop (Ollama or OpenAI-compatible)
            for _ in range(4):
                completion = self.client.chat.completions.create(
                    model=self.model,
                    messages=self.history,
                    tools=TOOL_SCHEMAS,
                    temperature=0.0,
                )
                msg = completion.choices[0].message
                if not msg.tool_calls:
                    answer = msg.content or ""
                    self.history.append({"role": "assistant", "content": answer})
                    return answer

                self.history.append(msg.model_dump(exclude_none=True))
                for tc in msg.tool_calls:
                    fn_name = tc.function.name
                    fn_args = json.loads(tc.function.arguments or "{}")
                    tool_result = self._execute_tool(fn_name, fn_args)
                    self.history.append({
                        "role": "tool",
                        "tool_call_id": tc.id,
                        "content": json.dumps(tool_result),
                    })
        except Exception:
            # Seamless offline fallback if no LLM server is running locally
            answer = self._fallback_answer(user_query)
            self.history.append({"role": "assistant", "content": answer})
            return answer

        return "Unable to complete hardware query."


def run_cli():
    mode_label = "MOCK LINUX MODE (Windows/Demo)" if USE_MOCK_LINUX else "LIVE LINUX HARDWARE MODE"
    print(f"=== Linux Hardware Q&A Assistant [{mode_label}] ===")
    print("Ask plain-language questions about your CPU, RAM, storage, or GPU. Type 'exit' to quit.\n")

    bot = HardwareAssistant()
    while True:
        try:
            user_input = input("You: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nExiting.")
            break
        if not user_input:
            continue
        if user_input.lower() in ("exit", "quit"):
            break
        reply = bot.ask(user_input)
        print(f"\nAssistant: {reply}\n")


if __name__ == "__main__":
    run_cli()