#!/usr/bin/env python3
"""The run allowlist covers every .claude/bin script that pre-flight and the lanes call (#38).

Onboard writes the base list from run-workflow.md -> "Mid-run permission prompts", so a
script missing there stalls a fresh install on a prompt (and a headless run never starts).
"""
import importlib.util
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUN_WORKFLOW = ROOT / "skills/super-board/references/run-workflow.md"
CALLERS = [
    RUN_WORKFLOW,
    ROOT / "workflows/super-board-wave.js",
    ROOT / "skills/super-build/SKILL.md",
    ROOT / "skills/super-qa/SKILL.md",
    ROOT / "skills/super-review/SKILL.md",
]
# Not on the base list on purpose: the legacy dispatcher is spawned by the user, and the
# merge gate is offered with the merge lines (onboard -> Permissions), listed below the base.
EXEMPT = {"super-board-run.sh"}
FORGE = "super-board-forge.py"
# Verbs a skill uses only when a person runs it outside the board, where asking is fine.
STANDALONE = {"super-build": {"board inspect", "label ensure"}, "super-qa": {"board inspect"}}
REF = re.compile(r"(?:(bash|python3|source) )?\.claude/bin/([A-Za-z0-9_-]+\.(?:sh|py))")
RULE = re.compile(r'"(Bash\([^"]*\))"')

spec = importlib.util.spec_from_file_location("forge", ROOT / "scripts" / FORGE)
forge_module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(forge_module)

failures = []


def check(cond, msg):
    if not cond:
        failures.append(msg)


text = RUN_WORKFLOW.read_text()
section = text.split("## Mid-run permission prompts", 1)[1].split("\n## ", 1)[0]
base = section.split("plus your project's test runners", 1)[0]
rules = set(RULE.findall(section))  # base list + merge lines
base_rules = set(RULE.findall(base))


def covered(script, form, pool):
    forms = [form] if form else ["bash", "python3", "source", None]
    for f in forms:
        target = f".claude/bin/{script}" if f is None else f"{f} .claude/bin/{script}"
        if f"Bash({target}:*)" in pool:
            return True
    return f"Bash(SUPER_QA_CONFIG=* .claude/bin/{script} *)" in rules  # called with its claim in front


for path in CALLERS:
    for form, script in set(REF.findall(path.read_text())):
        if script in EXEMPT:
            continue
        if script == FORGE:  # one rule per verb, checked below
            check(not form, f"{path.relative_to(ROOT)} calls {FORGE} through {form}; the rules only match it by its path")
            continue
        pool = rules if script == "super-board-merge-gate.sh" else base_rules
        check(covered(script, form or None, pool),
              f"{path.relative_to(ROOT)} calls {(form + ' ') if form else ''}.claude/bin/{script}"
              " but the run allowlist has no rule for it")

# The forge module: a rule per verb, so "change merge" stays with the merge lines and
# making or renewing the bot's key is never allowed without asking.
forge = forge_module.VERBS
allowed = {m.group(1) for m in (re.fullmatch(rf"Bash\(\.claude/bin/{re.escape(FORGE)} ([^:]*):\*\)", rule) for rule in base_rules) if m}
check(allowed <= set(forge), f"base allowlist names verbs that do not exist: {sorted(allowed - set(forge))}")
for rule in rules:
    check(FORGE not in rule or re.search(rf"{re.escape(FORGE)} [a-z]+ [a-z-]+:\*", rule), f"{rule} allows more than one verb")
check("change merge" not in allowed, "change merge belongs to the merge lines, not the base list")
check(f"Bash(.claude/bin/{FORGE} change merge:*)" in rules, "the merge lines miss change merge")
for verb in ("auth bot", "auth renew", "change prune", "run halt"):
    check(verb not in allowed, f"{verb} must ask first")
for lane, verbs in forge_module.LANES.items():
    check(set(verbs) <= allowed, f"the {lane} lane uses verbs with no rule: {sorted(set(verbs) - allowed)}")
for path in CALLERS:
    used = {verb for verb in re.findall(rf"{re.escape(FORGE)} ([a-z]+ [a-z-]+)", path.read_text()) if verb in forge}
    missing = used - allowed - {"change merge"} - STANDALONE.get(path.parent.name, set())
    check(not missing, f"{path.relative_to(ROOT)} uses verbs with no rule: {sorted(missing)}")

# A Tester on a shared board names its claim in front of the script, and a rule for the script alone does not match that.
check("Bash(SUPER_QA_CONFIG=* .claude/bin/super-qa-file-bug.sh *)" in rules,
      "run-workflow.md has no rule for filing a bug under a claim")
for verb in ("lock recover", "lock probe"):
    check(verb not in allowed, f"{verb} is for a person and must ask first")

check(re.search(r'claude -p "/super-board run"', section) is not None,
      "run-workflow.md must say whether claude -p \"/super-board run\" is supported")
check(".claude/super-board/" in section and ".claude/worktrees/" in section,
      "run-workflow.md must say how a headless run writes .claude/super-board/ and .claude/worktrees/")

if failures:
    for f in failures:
        print(f"FAIL: {f}", file=sys.stderr)
    sys.exit(1)
print("PASS: test_run_allowlist.py")
