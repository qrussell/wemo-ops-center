"""CI test for the RTOS probe: runs it (script or built program) against mock_plug.py.

    python ci_test.py                      test rtos_probe.py with this Python
    python ci_test.py path/to/rtos_probe   test a built program (PyInstaller folder)

Runs read-only, write tests (answering YES) and discovery mode (answering Enter),
then checks the results with mock_plug.check_output(). Exit code 0 = passed.
"""
import os, shutil, subprocess, sys, tempfile, time, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
PORT = 49153


def main():
    target = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else None
    work = tempfile.mkdtemp(prefix="rtos-probe-test-")
    if target:
        cmd = [target]
        results = os.path.dirname(target)
    else:
        shutil.copy(os.path.join(HERE, "rtos_probe.py"), work)
        cmd = [sys.executable, "-I", os.path.join(work, "rtos_probe.py")]
        results = work
    for f in os.listdir(results):  # results from earlier runs would confuse the check
        if f.startswith("rtos-probe-"):
            p = os.path.join(results, f)
            shutil.rmtree(p) if os.path.isdir(p) else os.remove(p)

    mock = subprocess.Popen([sys.executable, "-I", os.path.join(HERE, "mock_plug.py"), str(PORT)])
    try:
        for _ in range(50):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{PORT}/setup.xml", timeout=1).read()
                break
            except OSError:
                time.sleep(0.2)
        runs = [(["127.0.0.1"], ""), (["127.0.0.1", "--write-tests"], "YES\n"), ([], "\n")]
        for args, answer in runs:
            print(f"--- {' '.join(cmd + args)}", flush=True)
            r = subprocess.run(cmd + args, input=answer, text=True, capture_output=True, timeout=600)
            print("\n".join(r.stdout.splitlines()[-4:]))
            if r.returncode != 0:
                print(r.stdout[-3000:], r.stderr[-3000:])
                sys.exit(f"exit code {r.returncode}")
        time.sleep(1.1)
    finally:
        mock.terminate()
    r = subprocess.run([sys.executable, "-I", os.path.join(HERE, "mock_plug.py"), "check", results, "write"])
    sys.exit(r.returncode)


if __name__ == "__main__":
    main()
