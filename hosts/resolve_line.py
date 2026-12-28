"""Prints resolve.lua as one line to paste into Resolve's console: resolve_line.py <picture> <out folder> [rule ...]"""
import os, sys
picture, out, *cases = sys.argv[1:]
cases = cases or ["plain", "alpha", "hold", "previous", "reach", "position", "plain:hold", "plain:position"]
with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "resolve.lua"), encoding="utf-8") as f:
    code = " ".join(line.strip() for line in f if not line.startswith("--"))
slash = lambda p: p.replace("\\", "/")
print(f'PICTURE = "{slash(picture)}"; OUT = "{slash(out)}"; CASES = {{ ' + ", ".join(f'"{c}"' for c in cases) + " }; " + code)
