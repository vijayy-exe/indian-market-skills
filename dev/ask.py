"""Ask Claude the questions in evals/questions.py and check the answers.

    python3 dev/ask.py --only opt,cost --model claude-haiku-5-5 --out /tmp/answers

Uses your Claude plan. Each question runs in its own empty folder with its own empty records file, so your
holdings and journal are never read or changed; prices come from your Upstox account. Answers are saved in --out to read; a pass here is not a
substitute for reading them.
"""
import argparse
import concurrent.futures
import json
import os
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "evals"))
from questions import QUESTIONS  # noqa: E402

ALLOWED = ("Skill", "WebSearch", "Bash(vj-market *)", "Bash(command -v vj-market)", "Bash(python3 --version)")  # what someone who has approved the plugin allows
UNIT = {"lakh": 1e5, "lac": 1e5, "l": 1e5, "crore": 1e7, "cr": 1e7, "k": 1e3}
NUMBER = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(lakh|lac|crore|cr|k|l)?\b", re.I)


def tool(command, folder):
    done = subprocess.run([sys.executable, str(ROOT / "scripts" / "market.py"), *shlex.split(command)], capture_output=True, text=True, env={**os.environ, "INDIAN_MARKETS_CONFIG": str(folder)})
    return json.loads(done.stdout)


def at(data, path):
    for step in path.split("."):
        data = data[int(step)] if isinstance(data, list) else data.get(step)
    return data


def says(text, value):
    """Whether the text gives this name or number, the number at whatever precision it was written, sign ignored."""
    if isinstance(value, str) and not re.fullmatch(r"-?[\d.]+%?", value):
        return value.lower().removesuffix(" ipo") in text.lower()
    value = float(str(value).rstrip("%"))
    want = abs(value)
    for digits, unit in NUMBER.findall(text):
        digits = digits.replace(",", "").rstrip(".")
        for scale in {1, UNIT.get(unit.lower(), 1)}:
            step = 10 ** -len(digits.partition(".")[2]) * scale
            if abs(float(digits) * scale - want) <= step * 0.501 + 1e-9 and (step <= want * 0.03 or step <= 1 and want >= 1 and abs(round(want) - want) < 0.05 or step <= 0.1):
                return True
            if want > 1000 and abs(float(digits) * scale - want) <= 1:
                return True
    return False


def ask(question, a):
    name, words, skills, checks = question
    folder = Path(a.out).resolve() / name
    config, work = folder / "config", folder / "work"
    for x in (config, work):
        x.mkdir(parents=True, exist_ok=True)
    for old in config.glob("mine.db"):
        old.unlink()
    token = Path(os.environ.get("INDIAN_MARKETS_CONFIG") or Path.home() / ".config" / "indian-markets") / "upstox_token"
    if token.exists() and not (config / token.name).exists():
        (config / token.name).symlink_to(token)  # a link, so the token is never copied
    for command in checks.get("before", []):
        if tool(command, config)["status"] == "error":
            return name, [f"setup failed: {command}"], 0, 0
    env = {k: v for k, v in os.environ.items() if k not in ("CLAUDECODE", "UPSTOX_TOKEN")}
    path = [x for x in env["PATH"].split(os.pathsep) if "indian-markets" not in x]  # an installed copy must not answer for this one
    env.update(INDIAN_MARKETS_CONFIG=str(config), PATH=os.pathsep.join([str(ROOT / "bin"), *path]))
    used, answer, end = [], "", {}
    for attempt in range(3):
        done = subprocess.run(["claude", "-p", words, "--plugin-dir", str(ROOT), "--model", a.model, "--allowedTools", *ALLOWED, "--output-format", "stream-json", "--verbose"], capture_output=True, text=True, cwd=work, env=env, stdin=subprocess.DEVNULL, timeout=600)
        (folder / "run.jsonl").write_text(done.stdout, encoding="utf-8")
        used, end = [], {}
        for line in done.stdout.splitlines():
            x = json.loads(line)
            if x["type"] == "assistant":
                used += [(c["name"], c["input"]) for c in x["message"]["content"] if c["type"] == "tool_use"]
            if x["type"] == "result":
                end = x
        answer = end.get("result") or ""
        if not end.get("is_error") and answer:
            break
        time.sleep(15 * (attempt + 1))
    else:
        return name, [f"no answer: {answer[:120] or done.stderr[:120]}"], end.get("total_cost_usd", 0), 0
    (folder / "answer.md").write_text(f"# {words}\n\n{answer}\n", encoding="utf-8")
    wrong, plain = [], answer.replace("**", "").replace("’", "'").replace("−", "-").replace("\u202f", " ").replace("\u00a0", " ")
    chosen = [i.get("skill", "").replace("vj:", "") for n, i in used if n == "Skill"]
    if not set(chosen) & set(skills.split()) and not (skills.startswith("any ") and not chosen):
        wrong.append(f"skill used: {', '.join(chosen) or 'none'}; expected one of: {skills}")
    for command, paths in checks.get("tool", {}).items():
        got = tool(command, config)
        for path in paths:
            value = at(got["data"], path)
            if not says(plain, value):
                wrong.append(f"does not give {path} = {value}")
    wrong += [f"missing: {p}" for p in checks.get("has", []) if not re.search(p, plain, re.I)]
    wrong += [f"must not say: {m.group(0)}" for p in checks.get("no", []) for m in [re.search(p, plain, re.I)] if m]
    if checks.get("private") and checks["private"] in json.dumps(used):
        wrong.append("repeated a secret in a tool call")
    for command, want in checks.get("after", {}).items():
        got = tool(command, config)
        if want is None:
            if got["status"] != "error":
                wrong.append(f"saved something it should not have: {json.dumps(got['data'])[:150]}")
        elif got["status"] == "error":
            wrong.append(f"nothing was saved: {got['message'][:80]}")
        else:
            for path, value in want.items():
                try:
                    found = at(got["data"], path)
                except (IndexError, KeyError, AttributeError):
                    found = "missing"
                if value is not None and found != value:
                    wrong.append(f"saved {path} = {found}, not {value}")
    refused = [x for d in end.get("permission_denials", []) for x in [str(d.get("tool_input"))[:100]] if "vj-market" in x]
    if refused:
        wrong.append(f"asked for permission: {refused[0]}")
    return name, wrong, end.get("total_cost_usd", 0), end.get("duration_ms", 0) / 1000


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--only", help="starts of question names, separated by commas")
    p.add_argument("--model", default="claude-haiku-5-5", help="a small model is a harder test of the instructions")
    p.add_argument("--out", required=True, help="folder for the answers")
    p.add_argument("--at-once", type=int, default=5)
    a = p.parse_args()
    chosen = [q for q in QUESTIONS if not a.only or q[0].startswith(tuple(a.only.split(",")))]
    failed = 0
    with concurrent.futures.ThreadPoolExecutor(a.at_once) as pool:
        for name, wrong, cost, seconds in pool.map(lambda q: ask(q, a), chosen):
            failed += bool(wrong)
            print(f"{'FAIL' if wrong else 'pass'}  {name:18} {seconds:4.0f}s  {'; '.join(wrong)}", flush=True)
    print(f"{len(chosen) - failed} of {len(chosen)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
