from assistant import HardwareAssistant


def run_verification():
    print("=== Running Problem 2 Automated Verification Suite ===\n")

    # Test 1: RAM Capacity & Upgrade Question (with full SMBIOS access)
    bot = HardwareAssistant(simulate_no_sudo=False)
    ans1 = bot.ask("How much RAM do I have?")
    assert "16.0 GB" in ans1 and "DDR5" in ans1, f"Unexpected RAM answer: {ans1}"
    print(f"[PASS] Test 1 (Installed RAM):\n  -> {ans1}\n")

    ans2 = bot.ask("Can I add more RAM, and how much?")
    assert "1 of 2 physical slots" in ans2 and "48 GB" in ans2, f"Unexpected upgrade answer: {ans2}"
    print(f"[PASS] Test 2 (RAM Upgrade Check):\n  -> {ans2}\n")

    # Test 2: Permission Denial Handling (No sudo -> Must admit unknown, never hallucinate)
    unprivileged_bot = HardwareAssistant(simulate_no_sudo=True)
    ans3 = unprivileged_bot.ask("Can I add more RAM, and how much?")
    assert "cannot confirm" in ans3.lower() and "sudo dmidecode" in ans3.lower(), (
        f"Assistant should admit uncertainty without sudo: {ans3}"
    )
    print(f"[PASS] Test 3 (Permission Denial / No Hallucination):\n  -> {ans3}\n")

    # Test 3: NVMe Storage Inspection
    ans4 = bot.ask("Is my SSD NVMe?")
    assert "NVMe SSD" in ans4 and "Samsung SSD 980 PRO" in ans4, f"Unexpected storage answer: {ans4}"
    print(f"[PASS] Test 4 (NVMe Storage Check):\n  -> {ans4}\n")

    # Test 4: Multi-Turn Context Follow-Up ("and what about the GPU?")
    ans5 = bot.ask("and what about the GPU?")
    assert "NVIDIA" in ans5 or "Intel" in ans5, f"Unexpected GPU follow-up answer: {ans5}"
    print(f"[PASS] Test 5 (Multi-Turn Follow-Up):\n  -> {ans5}\n")

    # Test 5: Tool Allow-List Security Guardrail
    blocked = bot._execute_tool("rm_rf_system", {})
    assert "error" in blocked and "allow-list" in blocked["error"], f"Allow-list failed: {blocked}"
    print(f"[PASS] Test 6 (Allow-List Security Check):\n  -> {blocked}\n")

    print("All Problem 2 automated verification tests passed!")


if __name__ == "__main__":
    run_verification()