"""Learning evidence from correlated checker tool results, never final prose."""
import re
import shlex


def checker(command: str) -> bool:
    try:
        parts = shlex.split(command)
    except ValueError:
        return False
    # Compound commands can print fabricated success after a failing check.
    if any(c in command for c in (";", "&", "|", "\n", "\r", ">", "<", "`", "$")):
        return False
    if not parts:
        return False
    executable = parts[0].replace("\\", "/").rsplit("/", 1)[-1].lower()
    executable = executable.removesuffix(".exe")
    if any(arg in parts for arg in ("--help", "-h", "--version", "--collect-only",
                                      "--co", "--fixtures", "--fixtures-per-test")):
        return False
    if executable == "pytest":
        return True
    if re.fullmatch(r"python(?:[0-9]+(?:\.[0-9]+)?)?", executable):
        args = parts[1:]
        while args and args[0] in {"-u", "-B", "-I", "-X"}:
            flag = args.pop(0)
            if flag == "-X":
                if not args or args.pop(0) != "utf8":
                    return False
        return len(args) >= 2 and args[:2] in (
            ["-m", "pytest"], ["-m", "unittest"])
    return executable in {"npm", "pnpm"} and parts[1:] in (
        ["test"], ["run", "test"], ["run", "build"])


def evidence(events: list[dict]) -> dict:
    pending = {}
    checks = []
    readonly = {"Read", "Glob", "Grep", "WebSearch", "WebFetch", "TodoWrite", "ToolSearch"}
    for event in events:
        message = event.get("message") or {}
        if not isinstance(message, dict):
            continue
        content = message.get("content") or []
        if not isinstance(content, list):
            continue
        for block in content:
            if not isinstance(block, dict):
                continue
            if event.get("type") == "assistant" and block.get("type") == "tool_use":
                args = block.get("input") or {}
                if (block.get("name") in {"Bash", "bash"} and isinstance(args, dict)
                        and checker(str(args.get("command") or ""))):
                    if isinstance(block.get("id"), str) and block["id"]:
                        pending[block["id"]] = str(args["command"])
                elif block.get("name") not in readonly:
                    # Checks must describe the state after the final edit.
                    checks.clear()
                    pending.clear()
            if event.get("type") != "user" or block.get("type") != "tool_result":
                continue
            command = pending.pop(block.get("tool_use_id"), None)
            if command is None:
                continue
            text = block.get("content") or ""
            if isinstance(text, list):
                text = "\n".join(str(b.get("text") or "") for b in text
                                 if isinstance(b, dict) and b.get("type") == "text")
            text = str(text)
            failed = bool(block.get("is_error")) or bool(re.search(
                r"\b[1-9][0-9]* (?:failed|errors?)\b|FAILED|FAIL |error TS[0-9]+", text))
            passed = not failed and bool(re.search(
                r"\b[1-9][0-9]* passed\b|Ran [1-9][0-9]* tests?[\s\S]*\bOK\b"
                r"|\bTests:.*[1-9][0-9]* passed|built in [0-9]", text))
            checks.append({"command": command, "passed": passed, "failed": failed})
    # A failed check remains negative until that same command passes again.
    latest = {c["command"]: c for c in checks}
    verdict = (False if any(c["failed"] for c in latest.values()) else
               True if latest and all(c["passed"] for c in latest.values()) else None)
    return {"source": "tool_result", "passed": verdict, "checks": list(latest.values())}


def outcome(run: dict) -> bool | None:
    if run.get("status") in {"failed", "timed_out"} or run.get("is_error"):
        return False
    if run.get("status") != "succeeded":
        return None
    if run.get("exit_code") not in (None, 0):
        return False
    proof = run.get("verification")
    if not isinstance(proof, dict) or proof.get("source") != "tool_result":
        return None
    checks = proof.get("checks")
    if not isinstance(checks, list) or not checks:
        return None
    if proof.get("passed") is False:
        return False
    if proof.get("passed") is True and all(isinstance(c, dict) and
            c.get("passed") is True and not c.get("failed") for c in checks):
        return True
    return None
