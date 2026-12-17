# Pocket Garage - an unofficial, modified iOS version of Save Garage.
# Based on Save Garage by NotHGM (https://github.com/NotHGM/save-garage). GNU GPL v3; see LICENSE and NOTICE.
"""Starts the unchanged Save Garage engine inside the iOS app.

The Swift side (EngineController.swift) has already set the environment the engine reads at import:
SAVEGARAGE_INPROC=1 (no subprocesses on iOS), SAVEGARAGE_HTTP=python (no curl), SAVEGARAGE_DATA (the app's Documents),
SAVEGARAGE_PORT and SAVEGARAGE_TOKEN (a free port on 127.0.0.1 and a per-launch session token), SAVEGARAGE_NO_BROWSER,
SSL_CERT_FILE (certifi's bundle: Python on iOS has no CA store) and PG_SG_ROOT (the engine's folder in the bundle).

This does what engine/main.py does under `if __name__ == '__main__'`, step by step, so that the host can set
app.SHELL_OPEN (show a folder) between `import app` and `app.main()`."""
import ctypes
import os
import sys
import traceback

ROOT = os.environ['PG_SG_ROOT']
for p in (os.path.join(ROOT, 'vendor'), os.path.join(ROOT, 'engine', 'workers'), os.path.join(ROOT, 'engine'),
          os.path.join(os.path.dirname(os.path.abspath(__file__)))):
    if p not in sys.path:
        sys.path.insert(0, p)
sys.argv = [os.path.join(ROOT, 'engine', 'main.py')]


def say(msg):
    print('[pocket-garage] ' + msg, flush=True)


def open_folder(path):
    """app.SHELL_OPEN: open the Files app at the folder (it lives in the app's Documents, which Files shows)."""
    try:
        fn = ctypes.CDLL(None).pocketgarage_open_folder
        fn.argtypes = [ctypes.c_char_p]
        fn(os.fsencode(str(path)))
    except Exception as e:
        raise OSError('could not open %s: %s' % (path, e))


def stdio_to_log():
    """EngineController points file descriptors 1 and 2 at Documents/Logs/engine.log. Python on iOS may send
    sys.stdout and sys.stderr to the system log instead, so the engine's lines would never reach that file: write
    them to the descriptors."""
    for name, fd in (('stdout', 1), ('stderr', 2)):
        try:
            if getattr(sys, name).fileno() == fd:
                continue
        except Exception:
            pass
        try:
            setattr(sys, name, open(fd, 'w', buffering=1, encoding='utf-8', errors='backslashreplace', closefd=False))
        except Exception:
            pass


def run():
    stdio_to_log()
    say('Python %s on %s, engine at %s' % (sys.version.split()[0], sys.platform, ROOT))
    import main as sgmain                       # engine/main.py, imported (not run): its __main__ block stays idle
    import stdfds
    stdfds.repair()
    sgmain._fix_stdio()
    sgmain.stack_dump_later()
    import bootstrap
    bootstrap.run(sgmain.BASE)                  # finds no build.json in the bundle: never installs anything
    try:
        import ios_patches                      # small iOS-only adjustments outside the engine (ios/PocketGarage/py)
        ios_patches.apply()
    except Exception:
        traceback.print_exc()
    import app
    app.SHELL_OPEN = open_folder
    try:
        import ios_patches
        ios_patches.mirror_job_log(app)
    except Exception:
        traceback.print_exc()
    app.main()


if __name__ == '__main__':
    try:
        run()
    except SystemExit:
        raise
    except BaseException:
        traceback.print_exc()
        raise SystemExit(1)
