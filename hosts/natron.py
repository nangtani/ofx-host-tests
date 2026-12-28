"""Runs inside Natron: NatronRenderer -t natron.py. Settings come from the environment (see run.py)."""
import os, sys, traceback
RULES = ["plain", "alpha", "hold", "previous", "reach", "position"]
out = os.environ["OFX_HOST_TESTS_OUT"]
frames = [int(f) for f in os.environ["OFX_HOST_TESTS_FRAMES"].split(",")]
cases = os.environ["OFX_HOST_TESTS_CASES"].split(",")
report = os.environ["OFX_HOST_TESTS_REPORT"]


def lines():
    if not os.path.exists(report):
        return []
    with open(report) as f:
        return f.readlines()


def count():
    return len(lines())


def label(before, case):
    """Adds the case to the lines the render has just written."""
    all = lines()
    with open(report, "w") as f:
        f.writelines(all[:before] + ['{"case":"%s",%s' % (case, line[1:]) for line in all[before:]])


try:
    from NatronEngine import natron
    app = globals().get("app1") or natron.getInstance(0)
    ids = [i for i in natron.getPluginIDs() if "ofxhosttests" in i]
    print("host test plug-ins:", ids)
    base = app.createNode("net.sf.openfx.ConstantPlugin")
    pattern = app.createNode("org.ofxhosttests.pattern")
    print("connect", pattern.connectInput(0, base))
    for case in cases:
        rule, _, judged = case.partition(":")
        far = rule == "far"
        rule = "reach" if far else rule
        judged = "plain" if rule in ("size", "height", "lasts") else judged
        effect = app.createNode("org.ofxhosttests." + rule)
        if far:
            effect.getParam("reach").setValue(19200, 90)
        judge = app.createNode("org.ofxhosttests.judge")
        judge.getParam("rule").setValue(RULES.index(judged or rule))
        writer = app.createWriter(os.path.join(out, case.replace(":", "-as-") + ".####.png").replace("\\", "/"))
        print(rule, effect.connectInput(0, pattern), judge.connectInput(0, effect), writer.connectInput(0, judge))
        for f in frames:
            before = count()
            app.render(writer, f, f)
            label(before, case)
except Exception:
    traceback.print_exc()
sys.stdout.flush()
os._exit(0)
