"""Runs inside Natron for compare.py: renders each effect of the plan and notes the settings it had."""
import json, os, re, sys, traceback

folder = os.environ["OFX_COMPARE_DIR"]
part = os.environ["OFX_COMPARE_PART"]
with open(os.path.join(folder, "plan" + part + ".json")) as f:
    plan = json.load(f)
log = open(os.path.join(folder, "natron" + part + ".jsonl"), "a")


def note(**line):
    log.write(json.dumps(line) + "\n")
    log.flush()


def settings(node):
    all = {}
    for p in node.getParams():
        try:
            n = p.getNumDimensions()
            all[p.getScriptName()] = [p.getValue(d) for d in range(n)] if n > 1 else p.getValue()
        except (AttributeError, TypeError):
            pass  # a button, a group or a curve
    return all


def change(p, dimension, how, value):
    many = p.getNumDimensions() > 1
    if how == "add":
        value += p.getValue(dimension) if many else p.getValue()
    p.setValue(value, dimension) if many else p.setValue(value)


def one(case, app, sources, ids):
    made = []
    try:
        effect = app.createNode(ids[case["effect"].lower().removeprefix("ofx.")])
        made.append(effect)
        labels = [effect.getInputLabel(i) for i in range(effect.getMaxInputCount())]
        inputs = [re.sub(r"\W", "_", n) for n in labels]  # as the helper spells them
        # Some effects have more inputs in Natron than elsewhere; those stay empty.
        clip = "Source" if "Source" in inputs else next((n for n in inputs if n not in case["layers"]), None)
        for i, name in enumerate(inputs):
            if name == clip:
                effect.connectInput(i, sources[0])
            elif name in case["layers"] and case["second"]:
                effect.connectInput(i, sources[1])
                enable = effect.getParam("enableMask_" + labels[i])
                if enable:
                    enable.setValue(True)
        start = settings(effect)
        menus = {p.getScriptName(): p.getOptions() for p in effect.getParams() if hasattr(p, "getOptions")}
        for name, dimension, how, value in case["set"]:
            p = effect.getParam(name)
            if p:
                change(p, dimension, how, value)
        save = app.createNode("org.ofxhosttests.save")
        made.append(save)
        save.getParam("file").setValue(os.path.join(folder, "natron", case["name"] + ".f32"))
        save.connectInput(0, effect)
        writer = app.createWriter(os.path.join(folder, "natron", "writer" + part + ".####.png").replace("\\", "/"))
        made.append(writer)
        writer.connectInput(0, save)
        app.render(writer, case["frame"], case["frame"])
        return {"inputs": inputs, "menus": menus, "start": start, "settings": settings(effect)}
    finally:
        for node in reversed(made):
            node.destroy()


try:
    from NatronEngine import natron
    app = globals().get("app1") or natron.getInstance(0)
    ids = {i.lower().replace(":", "_"): i for i in natron.getPluginIDs()}
    app.addFormat("ofxhosttests %dx%d 1.0" % tuple(plan["size"]))
    size = app.getProjectParam("outputFormat")
    size.setValue([i for i in range(size.getNumOptions()) if "ofxhosttests" in size.getOption(i)][0])
    app.getProjectParam("frameRate").setValue(plan["fps"])
    for i in (0, 1):
        app.getProjectParam("frameRange").setValue(plan["range"][i], i)
    base = app.createNode("net.sf.openfx.ConstantPlugin")
    sources = []
    for file in plan["pictures"]:
        node = app.createNode("org.ofxhosttests.picture")
        node.connectInput(0, base)
        node.getParam("file").setValue(file)
        sources.append(node)
    for case in plan["cases"]:
        note(started=case["name"])
        try:
            note(name=case["name"], **one(case, app, sources, ids))
        except KeyError:
            note(name=case["name"], error="Natron has no such effect")
        except Exception as e:
            note(name=case["name"], error=repr(e))
    note(finished=True)
except Exception:
    traceback.print_exc()
sys.stdout.flush()
os._exit(0)
