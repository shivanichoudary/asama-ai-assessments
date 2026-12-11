# Problem 2: Hardware Q&A Assistant for Your Linux Laptop

A read-only, privacy-preserving CLI assistant that answers plain-language questions about a Linux laptop's hardware (`CPU`, `RAM & upgrade slots`, `NVMe/SATA storage`, and `GPU`) by invoking strictly allow-listed system inspection tools.

## Architecture & Engineering Choices

1. **Strict Read-Only Tool Allow-List (`system_tools.py`):**
   - Never grants an LLM arbitrary shell access. Only four predefined read-only functions (`get_cpu_info`, `get_memory_info`, `get_storage_info`, `get_gpu_info`) are exposed, executed via `subprocess.run(..., shell=False)`.
   - Uses structured JSON flags (`lscpu -J`, `lsblk -J`) and `/proc/meminfo` parsing for deterministic extraction.

2. **Graceful Permission & Distro Handling:**
   - Checks binary availability (`shutil.which`) before execution so missing tools on minimal distros fail cleanly.
   - When `dmidecode -t memory` fails without root privileges (`Permission denied`), the tool returns `unknown_requires_sudo` and instructs the model to admit what cannot be verified rather than hallucinating slot counts or max RAM.

3. **Privacy-First Local Execution & Deterministic Fallback (`assistant.py`):**
   - Defaults to a local Ollama endpoint (`http://localhost:11434/v1`) so hardware identifiers never leave the laptop, while remaining configurable for any OpenAI-compatible provider (`LLM_BASE_URL`, `LLM_MODEL`, `OPENAI_API_KEY`).
   - Includes a deterministic offline fallback router so the CLI works out-of-the-box even when no local LLM daemon is running.
   - Automatically enables realistic Linux hardware mock mode (`USE_MOCK_LINUX`) when run on non-Linux hosts (e.g., Windows) or when `HARDWARE_MOCK=1` is set.

## How to Run & Verify

```bash
# 1. Run automated verification suite
python test_assistant.py

# 2. Launch the interactive CLI Q&A assistant
python assistant.py