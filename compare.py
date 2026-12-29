"""Renders every installed OpenFX effect in Natron and in FilmCraft's helper, and lists the differences.

python build.py
python compare.py --natron <NatronRenderer> --helper <filmcraft-helper-ofx> [--only words] [--expect results.json]

Both get the same picture, time and settings: the settings are read back from Natron and given to the helper.
Natron must load the same plug-in files as the helper; the README says how.
"""
import argparse, json, math, operator, os, queue, re, subprocess, sys, tempfile, threading, time
from array import array
from concurrent.futures import ThreadPoolExecutor

from run import HERE, chunk_png

W, H, FPS, FRAME, SECONDS = 320, 180, 24, 240, 20
ROW, SIZE = W * 16, W * H * 16
PAD = 2048  # the most room around the picture FilmCraft gives
SAME, VISIBLE = 0.002, 0.01
# Sliders that a changed value would make slow or meaningless.
KEEP = re.compile(r"mix|quality|iter|first|last|frame|seed", re.I)


# ---- the two pictures ------------------------------------------------------------------------

def first_picture():
    """A gradient with a green screen, a skin-coloured disc, stripes and a little noise. Opaque."""
    a = array("f")
    for y in range(H):
        for x in range(W):
            c = (x / W, y / H, 0.4)
            if 200 < x < 290 and 30 < y < 110:
                c = (0.05, 0.8, 0.1)
            if (x - 90) ** 2 + (y - 90) ** 2 < 1600:
                c = (0.9, 0.6, 0.45)
            if y > 140 and (x >> 3) & 1:
                c = (0.95, 0.95, 0.95)
            n = ((x * 7919 + y * 104729) % 97 / 97 - 0.5) * 0.06
            a.extend([min(1.0, max(0.0, v + n)) for v in c] + [1.0])
    return a.tobytes()


def second_picture():
    """A blue and yellow chequerboard; the yellow is half transparent (premultiplied)."""
    a = array("f")
    for y in range(H):
        for x in range(W):
            a.extend((0.1, 0.2, 0.9, 1.0) if (x // 32 + y // 32) & 1 else (0.475, 0.4, 0.05, 0.5))
    return a.tobytes()


def moved(picture, frame):
    """As the Picture effect draws it: 3 pixels to the right each frame."""
    cut = ROW - (round(frame) * 3 % W) * 16
    return b"".join(picture[r + cut:r + ROW] + picture[r:r + cut] for r in range(0, SIZE, ROW))


# ---- FilmCraft's helper ----------------------------------------------------------------------

class Helper:
    """One helper program, spoken to as FilmCraft does."""

    def __init__(self, exe, folder, name, pictures):
        self.exe, self.pictures, self.process = exe, pictures, None
        self.state = os.path.join(folder, "helper-state-" + name)
        os.makedirs(self.state, exist_ok=True)
        self.path = os.path.join(folder, name + ".frames")
        self.file = open(self.path, "w+b", buffering=0)
        self.errors = open(os.path.join(folder, name + ".log"), "ab")
        self.start()

    def start(self):
        env = {**os.environ, "FILMCRAFT_HELPER_STATE_DIR": self.state, "EFFECTCRAFT_HELPER_STATE_DIR": self.state, "OFX_GPU": "cpu"}
        self.process = subprocess.Popen([self.exe, "--effectcraft-helper"], env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.errors)
        self.lines = queue.Queue()
        threading.Thread(target=self.listen, args=(self.process, self.lines), daemon=True).start()
        self.ask({"op": "hello", "version": 1, "frames": self.path})
        found = self.ask({"op": "describe"}, 90)
        if found["op"] != "effects":
            raise RuntimeError(f"{self.exe}: {found}")
        self.effects = {e["manifest"]["id"]: e for e in found["effects"]}
        self.refused = found.get("errors", [])

    @staticmethod
    def listen(process, lines):
        for line in process.stdout:
            _, magic, reply = line.partition(b"@ec-helper ")
            if magic:
                lines.put(json.loads(reply))
        lines.put({"op": "stopped", "message": f"the helper stopped (exit {process.wait()})"})

    def send(self, message):
        try:
            self.process.stdin.write(json.dumps(message).encode() + b"\n")
            self.process.stdin.flush()
        except OSError:
            pass  # it has stopped, which `listen` reports

    def put(self, slot, pixels, w=W, h=H, origin=(0, 0)):
        at = slot * SIZE
        self.file.seek(at)
        self.file.write(pixels)
        return {"offset": at, "width": w, "height": h, "origin": list(origin), "scale": 1}

    def ask(self, message, seconds=40):
        self.send(message)
        end, asked = time.monotonic() + seconds, 0
        while True:
            try:
                r = self.lines.get(timeout=max(0.0, end - time.monotonic()))
            except queue.Empty:
                self.process.kill()
                r = {"op": "stopped", "message": f"no answer within {seconds} s"}
            if r["op"] in ("input_at", "layer_input"):
                asked += 1
                layer = r["op"] == "layer_input"
                picture = self.pictures[layer] if not layer or self.second else None
                image = picture and self.put(1 + asked % 6, moved(picture, r["time"] * FPS))
                self.send({"op": "image", "image": image or None})
            elif r["op"] == "params_at":
                self.send({"op": "params", "values": self.values})
            else:
                if r["op"] == "stopped":
                    self.process.wait()
                    self.process = None
                return r

    def render(self, effect, flat, texts, points, second, instance):
        """The picture (premultiplied, top row first), or what went wrong."""
        if not self.process:
            self.start()
        self.second, self.values, pad = second, (flat, texts), 0
        base = {"effect": effect, "instance": instance, "time": FRAME / FPS, "layer_size": [W, H]}
        if self.effects[effect]["padding"]:
            r = self.ask({"op": "padding", **base, "scale": 1, "flat": flat, "texts": texts})
            if r["op"] != "padding":
                return None, r.get("message", r["op"])
            pad = min(PAD, r["pixels"])
        w, h, picture = W + 2 * pad, H + 2 * pad, moved(self.pictures[0], FRAME)
        if pad:
            side, edge = bytes(pad * 16), bytes(w * 16 * pad)
            picture = edge + b"".join(side + picture[r:r + ROW] + side for r in range(0, SIZE, ROW)) + edge
            flat = [v + pad if i in points else v for i, v in enumerate(flat)]
            self.values = (flat, texts)
        frame = self.put(8, picture, w, h, (pad, pad))
        r = self.ask({"op": "render", **base, "frame": frame, "flat": flat, "texts": texts, "frame_rate": FPS, "frame_range": [0, SECONDS]})
        if r["op"] != "done":
            return None, r.get("message", r["op"])
        self.file.seek(frame["offset"])
        out = self.file.read(w * h * 16)
        if pad:
            out = b"".join(out[((y + pad) * w + pad) * 16:((y + pad) * w + pad + W) * 16] for y in range(H))
        self.send({"op": "destroy", "instance": instance})
        return out, None

    def close(self):
        if self.process:
            self.send({"op": "shutdown"})
            self.process.stdin.close()
            try:
                self.process.wait(10)
            except subprocess.TimeoutExpired:
                self.process.kill()
        self.file.close()
        self.errors.close()
        os.remove(self.path)


# ---- settings --------------------------------------------------------------------------------

def changes(manifest):
    """What the pass "changed" sets in Natron: every slider, angle, colour and position, a little."""
    out = []
    for p in manifest["params"]:
        kind, name = p["type"], p["id"]
        if kind == "slider" and not KEEP.search(name):
            low, high = p.get("sliderMin", p["min"]), p.get("sliderMax", p["max"])
            step = 0.15 * min(high - low, 1000)
            value = p["default"] + (step if p["default"] + step <= high else -step)
            part = re.fullmatch(r"(.+)_([xyzXYZ])", name)
            value = round(value) if p["integer"] else value
            out.append((part[1], "xyz".index(part[2].lower()), "set", value) if part else (name, 0, "set", value))
        elif kind == "angle":
            out.append((name, 0, "add", 20.0))
        elif kind == "color":
            out += [(name, i, "add", v) for i, v in enumerate((0.15, 0.05, -0.05))]
        elif kind == "point":
            out += [(name, 0, "add", W * 0.1), (name, 1, "add", H * 0.05)]
    return out


def near(a, b):
    try:
        return math.isclose(a, b, rel_tol=1e-4, abs_tol=1e-4)
    except TypeError:
        return a == b


def translate(manifest, natron, second):
    """Natron's settings as the helper takes them, which of the numbers are positions, the settings Natron
    doesn't have, and those that start at another value there."""
    start, values, menus = (natron.get(k, {}) for k in ("start", "settings", "menus"))
    flat, texts, points, missing, other = [], [], set(), [], []
    for p in manifest["params"]:
        kind, name = p["type"], p["id"]
        if kind == "layer":
            flat.append(1 if second else -1)
            continue
        if kind == "curve":
            texts.append(json.dumps(p["default"]))
            continue
        part = re.fullmatch(r"(.+)_([xyzXYZ])", name)
        if name in values:
            began, now = start[name], values[name]
        elif part and isinstance(values.get(part[1]), list):
            i = "xyz".index(part[2].lower())
            began, now = start[part[1]][i], values[part[1]][i]
        else:
            began = now = None
            missing.append(name)
        if kind == "popup" and now is not None and menus.get(name) != p["options"]:
            # Some menus list what the host offers, such as the channels, so go by the names. In others only
            # the wording differs.
            names = menus.get(name, [])
            if len(names) != len(p["options"]):
                began, now = (p["options"].index(names[v]) if v < len(names) and names[v] in p["options"] else None for v in (began, now))
            if now is None:
                missing.append(name)
        if kind in ("text", "hidden"):
            texts.append(str(now) if now is not None else p.get("default") or "")
        elif kind == "point":
            fx, fy = p["default"]
            if now is None:
                now = [fx * W, fy * H]
            else:
                # An absolute position is measured from the bottom in OpenFX and from the top in FilmCraft; an
                # offset isn't turned. The manifest doesn't say which it is, but the starting value does.
                turned, plain = (min(abs(began[1] - y * h) for h in (H, 1080)) for y in (1 - fy, fy))
                absolute = turned < plain or turned == plain and not re.search(r"size|translat|offset", name, re.I)
                if not (near(began[0], fx * W) and near(began[1], (1 - fy if absolute else fy) * H)):
                    other.append((name, began, [fx * W, (1 - fy if absolute else fy) * H]))
                now = [now[0], H - now[1] if absolute else now[1]]
                points.update((len(flat), len(flat) + 1))
            flat += now
        elif kind in ("color", "point3"):
            now = list(now or p["default"])
            if began and not all(map(near, began, p["default"])):
                other.append((name, began, p["default"]))
            flat += (now + [1.0])[:4] if kind == "color" else now[:3]
        else:
            if began is not None and not near(float(began), float(p["default"])):
                other.append((name, began, p["default"]))
            flat.append(float(p["default"] if now is None else now))
    return flat, texts, points, missing, other


# ---- the comparison --------------------------------------------------------------------------

def finite(picture):
    """Natron passes infinite values on. FilmCraft's helper makes them the brightest value of a half float."""
    a = array("f", picture)
    if math.inf not in a and -math.inf not in a:
        return picture
    return array("f", (v if abs(v) != math.inf else math.copysign(65504.0, v) if i % 4 < 3 else float(v > 0) for i, v in enumerate(a))).tobytes()


def judge(want, got):
    """`same`, `close` (under 1 % of the picture visibly off) or `different`, how many % are off, and the most."""
    if want == got:
        return "same", 0.0, 0.0
    a, b = array("f", want), array("f", got)
    off = [d if d == d and d != math.inf else (0.0 if repr(x) == repr(y) else 1e9) for d, x, y in zip(map(abs, map(operator.sub, a, b)), a, b)]
    most = max(off)
    if most <= SAME:
        return "same", 0.0, most
    wrong = sum(max(off[i:i + 4]) > VISIBLE for i in range(0, len(off), 4)) * 100 / (W * H)
    return ("close" if wrong < 1 else "different"), wrong, most


def sheet(path, *pictures):
    """The pictures side by side, on grey, and the difference of the last two."""
    arrays = [array("f", p) for p in pictures]
    arrays.append(array("f", (v if i % 4 < 3 else 1.0 for i, v in enumerate(min(1.0, abs(x - y) * 4) if x == x and y == y else 1.0 for x, y in zip(*arrays[-2:])))))
    rows = bytearray()
    for y in range(H):
        rows += b"\0"
        for a in arrays:
            for i in range(y * W * 4, (y + 1) * W * 4, 4):
                back = 0.5 * (1 - a[i + 3])
                rows += bytes(int(min(1.0, max(0.0, v + back)) * 255) if v == v else 255 for v in a[i:i + 3])
    chunk_png(path, W * len(arrays), H, bytes(rows))


def finished(log):
    with open(log) as f:
        return '"finished"' in f.read()


def natron(exe, folder, part, cases, pictures):
    """Renders the cases, starting Natron again after one that stops it. The settings by case name."""
    log, left, results = os.path.join(folder, f"natron{part}.jsonl"), cases, {}
    env = {**os.environ, "OFX_PLUGIN_PATH": os.path.join(HERE, "build", "plugins"), "OFX_COMPARE_DIR": folder, "OFX_COMPARE_PART": str(part)}
    while left:
        with open(os.path.join(folder, f"plan{part}.json"), "w") as f:
            json.dump({"size": [W, H], "fps": FPS, "range": [0, SECONDS * FPS - 1], "pictures": pictures, "cases": left}, f)
        open(log, "w").close()
        with open(os.path.join(folder, f"natron{part}.log"), "ab") as out:
            p = subprocess.Popen([exe, "--no-settings", "--opengl", "disabled", "-t", os.path.join(HERE, "hosts", "natron_effects.py")], env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=out)
            size, since = 0, time.monotonic()
            while p.poll() is None:
                time.sleep(0.2)
                if os.path.getsize(log) != size:
                    size, since = os.path.getsize(log), time.monotonic()
                # Natron can hang as it closes, after everything is written.
                elif time.monotonic() - since > (1 if finished(log) else 60):
                    p.kill()
        with open(log) as f:
            lines = [json.loads(line) for line in f]
        done = {line["name"]: line for line in lines if "name" in line}
        results.update(done)
        started = [line["started"] for line in lines if "started" in line]
        for name in started:
            results.setdefault(name, {"error": "Natron stopped"})
        if not started:
            raise RuntimeError(f"Natron did not run the plan (see {folder}, natron{part}.log)")
        left = [c for c in left if c["name"] not in results]
    return results


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("--natron", metavar="EXE", required=True, help="NatronRenderer")
    a.add_argument("--helper", metavar="EXE", required=True, help="filmcraft-helper-ofx")
    a.add_argument("--only", metavar="WORDS", help="only effects whose id matches this regular expression")
    a.add_argument("--expect", metavar="JSON", help="results.json of an earlier run: show only what changed, and fail if anything did")
    a.add_argument("--out", help="folder for the results")
    a.add_argument("--jobs", type=int, default=3)
    a = a.parse_args()
    out = os.path.abspath(a.out or tempfile.mkdtemp(prefix="ofx-compare-"))
    if os.path.exists(os.path.join(out, "results.json")):
        sys.exit(f"{out} holds results already: choose another --out")
    for d in ("natron", "differences"):
        os.makedirs(os.path.join(out, d), exist_ok=True)
    pictures, files = [first_picture(), second_picture()], []
    for i, p in enumerate(pictures):
        files.append(os.path.join(out, f"picture{i + 1}.f32"))
        with open(files[-1], "wb") as f:
            f.write(p)

    with ThreadPoolExecutor(a.jobs) as pool:
        helpers = list(pool.map(lambda i: Helper(os.path.abspath(a.helper), out, f"helper{i}", pictures), range(a.jobs)))
        manifests = {i: e["manifest"] for i, e in helpers[0].effects.items() if not e["manifest"].get("transition") and "ofxhosttests" not in i}
        cases = []
        for i, m in sorted(manifests.items()):
            layers = [re.sub(r"^clip_", "", p["id"]) for p in m["params"] if p["type"] == "layer"]
            if a.only and not re.search(a.only, i, re.I):
                continue
            for kind in ["start", "changed"] + ["second"] * bool(layers):
                cases.append({"name": f"{i}-{kind}", "effect": i, "pass": kind, "frame": FRAME, "layers": layers, "second": kind == "second", "set": changes(m) if kind == "changed" else []})
        if not cases:
            sys.exit("No such effect.")
        found = {}
        for part in pool.map(lambda n: natron(os.path.abspath(a.natron), out, n, cases[n::a.jobs], files) if cases[n::a.jobs] else {}, range(a.jobs)):
            found.update(part)

        def drawn(name):
            """What Natron drew, once."""
            file = os.path.join(out, "natron", name + ".f32")
            if not os.path.exists(file):
                return None
            with open(file, "rb") as f:
                picture = finite(f.read())
            os.remove(file)
            return picture

        differ = {}

        def compare(n, helper):
            for k, case in list(enumerate(cases))[n::a.jobs]:
                theirs, m, want = found[case["name"]], manifests[case["effect"]], drawn(case["name"])
                r = {"effect": case["effect"], "pass": case["pass"]}
                yield case["name"], r
                flat, texts, points, missing, other = translate(m, theirs, case["second"])
                if case["pass"] == "start" and theirs.get("start"):
                    r["not_in_natron"], r["starts_differently"] = missing, other
                if case["second"] and "inputs" in theirs and not set(case["layers"]) & set(theirs["inputs"]):
                    r["result"], r["natron_error"] = "not comparable", "Natron offers no second picture here"
                    continue
                got, error = helper.render(case["effect"], flat, texts, points, case["second"], k + 1)
                if want is None:
                    r["natron_error"] = theirs.get("error", "no picture")
                if got is None:
                    r["helper_error"] = error
                got = got and finite(got)
                if want is None or got is None:
                    r["result"] = "both fail" if want is got else "Natron fails" if want is None else "helper fails"
                    continue
                r["result"], r["wrong"], r["most"] = judge(want, got)
                r["unchanged"] = want == moved(pictures[0], FRAME)
                if r["result"] != "same":
                    differ[case["name"]] = case, want, got
                    sheet(os.path.join(out, "differences", case["name"] + ".png"), want, got)

        done = {}
        for part in pool.map(lambda n: dict(compare(n, helpers[n])), range(a.jobs)):
            done.update(part)
        for h in helpers:
            h.close()
        # Natron doesn't always draw the same picture itself, so it draws these again.
        if differ:
            natron(os.path.abspath(a.natron), out, "-again", [case for case, _, _ in differ.values()], files)
        for name, (_, want, got) in differ.items():
            again = drawn(name)
            if again is not None and judge(want, again)[0] != "same":
                done[name]["natron_varies"] = True
                if judge(again, got)[0] == "same":
                    done[name].update(zip(("result", "wrong", "most"), judge(again, got)))

    # The comparison must be able to say no.
    control = judge(pictures[0], pictures[1])[0] == "different" and judge(pictures[0], moved(pictures[0], 1))[0] == "different"
    done = dict(sorted(done.items()))
    with open(os.path.join(out, "results.json"), "w") as f:
        json.dump(done, f, indent=1)
    before = {}
    if a.expect:
        with open(a.expect) as f:
            before = json.load(f)
    count, wrong = {}, 0
    for name, r in done.items():
        count[r["result"]] = count.get(r["result"], 0) + 1
        if name in before and before[name]["result"] == r["result"] or not a.expect and r["result"] == "same":
            continue
        # An effect that wasn't there before is shown, but is no failure.
        wrong += not a.expect or name in before
        was = f" (was {before[name]['result'] if name in before else 'not there'})" if a.expect else ""
        detail = f"{r['wrong']:.1f}% of the picture, at most {r['most']:.3g}" if "wrong" in r else r.get("helper_error") or r.get("natron_error")
        print(f"{r['result']:13}{was} {r['effect']} {r['pass']}: {detail}")
    print(f"\n{len(done)} pictures of {len({r['effect'] for r in done.values()})} effects:", ", ".join(f"{v} {k}" for k, v in sorted(count.items(), key=lambda c: -c[1])))
    if not control:
        print("The comparison called two different pictures the same: don't trust these results.")
    varies = [name for name, r in done.items() if r.get("natron_varies")]
    if varies:
        print("Natron drew these differently the second time:", ", ".join(varies))
    print("Results:", out)
    sys.exit(0 if control and not wrong else 1)


if __name__ == "__main__":
    main()
