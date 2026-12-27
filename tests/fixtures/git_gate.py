#!/usr/bin/env python3
"""A git that has accidents, for the lock tests. It stands on PATH before the real one, which is
its first argument, and reads what goes wrong from the JSON list in the file GIT_GATE.

A fault: on (the git command it strikes), times (how many calls; absent: all), and one of
  lose   the real command runs, and its answer is lost
  drop   the command never leaves this machine
  say    {rc, out, err}: this answer instead of the command
  meet   a port: wait there until the test lets everybody go, then run the command
  then   a shell command to run right after the real one, before its answer is given"""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys

real, words = sys.argv[1], sys.argv[2:]
plan = Path(os.environ['GIT_GATE'])
faults = json.loads(plan.read_text()) if plan.exists() else []
fault = next((one for one in faults if one['on'] in words and one.get('times', 1) > 0), None)
if fault and 'times' in fault:
    fault['times'] -= 1
    plan.write_text(json.dumps(faults))
fault = fault or {}
if 'say' in fault:
    sys.stdout.write(fault['say'].get('out', ''))
    sys.stderr.write(fault['say'].get('err', ''))
    sys.exit(fault['say'].get('rc', 0))
if 'meet' in fault:
    with socket.create_connection(('127.0.0.1', fault['meet'])) as gate:
        gate.recv(1)
if not (fault.get('lose') or fault.get('then')):
    if not fault.get('drop'):
        os.execv(real, [real, *words])
else:
    done = subprocess.run([real, *words], capture_output=True)
    if fault.get('then'):
        subprocess.run(fault['then'], shell=True, check=True, stdout=subprocess.DEVNULL)
    if not fault.get('lose'):
        sys.stdout.buffer.write(done.stdout)
        sys.stderr.buffer.write(done.stderr)
        sys.exit(done.returncode)
sys.stderr.write('fatal: the remote end hung up unexpectedly\n')
sys.exit(128)
