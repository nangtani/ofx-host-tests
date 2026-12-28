"""Builds the test plug-in into build/OfxHostTests.ofx.bundle."""
import os, shutil, subprocess, sys
here = os.path.dirname(os.path.abspath(__file__))
os.chdir(os.path.join(here, "plugin"))
target = os.path.join(here, "build", "target")
subprocess.run(["cargo", "build", "--release", "--target-dir", target], check=True)
folder, lib = {"win32": ("Win64", "ofx_host_tests.dll"), "darwin": ("MacOS", "libofx_host_tests.dylib")}.get(sys.platform, ("Linux-x86-64", "libofx_host_tests.so"))
out = os.path.join(here, "build", "plugins", "OfxHostTests.ofx.bundle", "Contents", folder)
os.makedirs(out, exist_ok=True)
shutil.copy(os.path.join(target, "release", lib), os.path.join(out, "OfxHostTests.ofx"))
print(out)
