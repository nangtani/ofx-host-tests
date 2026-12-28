"""Runs the OpenFX host tests in one or more hosts and prints a table.

python build.py
python run.py --natron <NatronRenderer> --filmcraft <name>=<filmcraft-cli> [--filmcraft ...]

A FilmCraft is any folder with filmcraft-cli and its helpers folder: a helper is tested by putting it
there. FilmCraft runs with its own settings folder, so yours aren't touched.
"""
import argparse, json, os, struct, subprocess, sys, tempfile, zlib
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
RULES = {
    "plain": "The picture arrives as it was sent",
    "alpha": "A not-premultiplied output is read as one",
    "hold": "\"Same as frame 2\" shows frame 2",
    "previous": "An effect gets the frame before, when it asks",
    "reach": "A larger picture area doesn't crop or shift",
    "position": "A position lands in the right place, right way up",
}
# The `reach` effect asking for more than a host may want to give: ten times the picture's width.
FAR = "far"
# Effects that pass the picture on only when the host did it right, so `plain` judges them.
SELF_JUDGED = {
    "size": "A size given as a share of the picture's width starts at the right size",
    "height": "The same, for a share of its height",
    "lasts": "An effect hears the same length when asked for its area as when it draws",
}
# Judged by the wrong rule, so these must fail in every host: they show the judge can say no.
CONTROLS = ["plain:hold", "plain:position"]
FRAMES = [5, 6]


def chunk_png(path, w, h, rows):
    """`rows`: 8 bit RGB, each row after a zero byte."""
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def grey_png(path, w=320, h=180):
    chunk_png(path, w, h, (b"\0" + b"\x80" * w * 3) * h)


def environment(report, **more):
    return {**os.environ, "OFX_PLUGIN_PATH": os.path.join(HERE, "build", "plugins"), "OFX_HOST_TESTS_REPORT": report, **more}


def call(cmd, env, log):
    r = subprocess.run(cmd, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=110)
    with open(log, "a", encoding="utf-8") as f:
        f.write(f"$ {cmd}\n{r.stdout}\n{r.stderr}\n[exit {r.returncode}]\n")
    return r.stdout


def read(report):
    if not os.path.exists(report):
        return []
    with open(report, encoding="utf-8") as f:
        return [json.loads(line) for line in f]


def natron(exe, cases, out):
    report = os.path.join(out, "report.jsonl")
    env = environment(report, OFX_HOST_TESTS_OUT=out, OFX_HOST_TESTS_FRAMES=",".join(map(str, FRAMES)), OFX_HOST_TESTS_CASES=",".join(cases))
    call([exe, "--no-settings", "--opengl", "disabled", "-t", os.path.join(HERE, "hosts", "natron.py")], env, os.path.join(out, "log.txt"))
    # One process for all: the script names the case before each render.
    results, lines = {c: [] for c in cases}, read(report)
    for line in lines:
        results.setdefault(line.get("case") or line["rule"], []).append(line)
    return results


def filmcraft(exe, cases, out):
    data, log = os.path.join(out, "data"), os.path.join(out, "log.txt")
    env = environment(os.path.join(out, "setup.jsonl"), EFFECTCRAFT_HELPER_STATE_DIR=os.path.join(out, "state"))
    os.makedirs(env["EFFECTCRAFT_HELPER_STATE_DIR"], exist_ok=True)
    grey, base = os.path.join(out, "grey.png"), os.path.join(out, "base.fcproj")
    grey_png(grey)

    # Each case has its own settings folder: FilmCrafts that start at the same moment in one folder can take
    # each other's "loading this plug-in" note for a crash, and block the plug-in.
    def cli(args, env=env):
        return call([exe, "--data-dir", data + env.get("OFX_HOST_TESTS_CASE", ""), *args], env, log)

    def script(name, commands, project, save, env=env):
        path = os.path.join(out, name + ".jsonl")
        with open(path, "w", encoding="utf-8") as f:
            f.writelines(json.dumps({"id": i, "params": p}) + "\n" for i, p in commands)
        done = [json.loads(line) for line in cli([*project, "--save-as", save, "run", path], env).splitlines() if line.startswith("{")]
        bad = [d for d in done if not d.get("ok")]
        if bad or len(done) != len(commands):
            raise RuntimeError(f"{name}: {bad or 'stopped early'} (see {log})")
        return done

    clip = script("base", [
        ("file.import", {"paths": [grey]}),
        ("file.newSequence", {"name": "Tests", "width": 320, "height": 180, "fps": 24}),
        ("source.open", {"item": 1}),
        ("source.overwrite", {}),
    ], [], base)[-1]["result"]["clips"][0]
    listed = json.dumps(json.loads(cli(["exec", "effects.list", '{"kind":"Video"}'])))
    ids = {}
    for part in listed.split('"'):
        if part.startswith("plugin:") and "ofxhosttests." in part:
            ids[part.rsplit(".", 1)[1]] = part

    def one(case):
        rule, judged = split(case)
        name = case.replace(":", "-as-")
        report = os.path.join(out, name + ".report.jsonl")
        mine, project = {**env, "OFX_HOST_TESTS_REPORT": report, "OFX_HOST_TESTS_CASE": "-" + name}, os.path.join(out, name + ".fcproj")
        if rule not in ids:
            return case, []
        steps = [("effects.apply", {"clips": [clip], "effect": ids[e]}) for e in ("pattern", rule, "judge")]
        steps.append(("effects.setParam", {"clip": clip, "effect": ids["judge"], "param": "rule", "value": list(RULES).index(judged)}))
        if case == FAR:
            steps.append(("effects.setParam", {"clip": clip, "effect": ids["reach"], "param": "reach", "value": [3200, 90]}))
        script(name, steps, ["--project", base], project, mine)
        if os.path.exists(report):
            os.remove(report)
        for f in FRAMES:
            cli(["--project", project, "render", "--seconds", str((f + 0.01) / 24), "--out", os.path.join(out, f"{name}.{f}.png")], mine)
        return case, read(report)

    with ThreadPoolExecutor(3) as pool:
        return dict(pool.map(one, cases))


def split(case):
    if case == FAR:
        return "reach", "reach"
    if case in SELF_JUDGED:
        return case, "plain"
    rule, _, judged = case.partition(":")
    return rule, judged or rule


def verdict(lines):
    if not lines:
        return "no result"
    if all(line["pass"] for line in lines):
        return "pass"
    worst = max(lines, key=lambda line: line["wrong"])
    if not worst["of"] or worst["input"] is None:
        return "FAIL no picture"
    return f"FAIL {100 * worst['wrong'] / worst['of']:.0f}% wrong"


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("--natron", metavar="EXE", help="NatronRenderer")
    a.add_argument("--filmcraft", metavar="NAME=EXE", action="append", default=[], help="filmcraft-cli; may be repeated")
    a.add_argument("--out", help="folder for reports, pictures and logs")
    a = a.parse_args()
    out = os.path.abspath(a.out or tempfile.mkdtemp(prefix="ofx-host-tests-"))
    hosts = [("Natron", natron, a.natron)] if a.natron else []
    for h in a.filmcraft:
        name, _, exe = h.rpartition("=")
        hosts.append((name or "FilmCraft", filmcraft, exe))
    if not hosts:
        sys.exit("Name at least one host (--natron, --filmcraft).")
    cases, table = [*RULES, FAR, *SELF_JUDGED, *CONTROLS], {}
    for name, run, exe in hosts:
        folder = os.path.join(out, name)
        if os.path.exists(folder):
            sys.exit(f"{folder} exists already: choose another --out")
        os.makedirs(folder)
        try:
            table[name] = run(os.path.abspath(exe), cases, folder)
        except Exception as e:
            print(f"{name}: {e}")
            table[name] = {}
    print("| Rule | " + " | ".join(table) + " |")
    print("|---" * (len(table) + 1) + "|")
    shown = {**RULES, FAR: "The same, when the area is larger than the host allows", **SELF_JUDGED}
    for r, text in shown.items():
        print(f"| {text} (`{r}`) | " + " | ".join(verdict(t.get(r)) for t in table.values()) + " |")
    good = True
    for name, t in table.items():
        for c in CONTROLS:
            if not t.get(c) or any(line["pass"] for line in t[c]):
                good = False
                print(f"{name}: control {c} did not fail, so its results can't be trusted")
    if good:
        print("Controls: the judge failed every wrong picture, as it should.")
    print("Reports:", out)
    sys.exit(0 if good and all(verdict(t.get(r)) == "pass" for t in table.values() for r in shown) else 1)


if __name__ == "__main__":
    main()
