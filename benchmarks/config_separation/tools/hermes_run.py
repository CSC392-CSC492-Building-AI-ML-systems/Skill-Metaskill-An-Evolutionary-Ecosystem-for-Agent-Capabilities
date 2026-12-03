"""Run a script on Hermes' own Python and bootstrap, as the evaluate agent adapter does
(metaskill/evaluate/hermes_agent.py): `python tools/hermes_run.py SCRIPT [ARGS...]`."""

import json
import subprocess
import sys

argv = json.loads(subprocess.run(["hermes", "--print-runtime-command"], capture_output=True, text=True,
                                 check=True).stdout)
code = argv[-1]
at = code.rindex("runpy.run_module(")
code = code[:at] + f"runpy.run_path({sys.argv[1]!r}, run_name='__main__')"
sys.exit(subprocess.run([*argv[:-1], code, *sys.argv[2:]]).returncode)
