"""Export the desktop's pure cleanup regexes to Android's build directory."""
import json
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import cleanup

output = Path(sys.argv[1]) / "com/roar/android/DesktopRules.java"
output.parent.mkdir(parents=True, exist_ok=True)
patterns = ("_INTERJ_RE", "_FALSE_START_RE", "_COLLAPSE_RE")
lines = ["package com.roar.android;", "", "final class DesktopRules {"]
for name in patterns:
    expr = json.dumps(getattr(cleanup, name).pattern, ensure_ascii=False)
    lines.append(f"    static final String {name[1:-3]} = {expr};")
lines.append("}")
output.write_text("\n".join(lines) + "\n", encoding="utf-8")
