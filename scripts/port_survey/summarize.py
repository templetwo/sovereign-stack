#!/usr/bin/env python3
"""Summarize port-survey logs (see sitecustomize.py here): one block per
refused target (kind, host, port), with the number of events, the threads they
came from, and the test files they were charged to; then the child programs
launched, by name, with counts. Prints no argument past a program's name."""

import collections
import json
import os
import re
import sys


def main(paths: list[str]) -> int:
    targets: dict = collections.defaultdict(list)
    spawns: collections.Counter = collections.Counter()
    for path in paths:
        with open(path) as fh:
            for line in fh:
                rec = json.loads(line)
                kind = rec["kind"]
                if kind in ("subprocess.Popen", "os.system", "os.posix_spawn", "os.exec"):
                    argv = rec.get("argv", "").split()
                    spawns[os.path.basename(argv[0]) if argv else "?"] += 1
                    continue
                if kind == "UpstreamBlocked":
                    m = re.search(r"to \(?'?([^ ,)']+)'?(?:, (\d+))?", rec.get("msg", ""))
                    key = (kind, m.group(1) if m else "?", m.group(2) if m else "")
                else:
                    key = (kind, rec.get("host"), rec.get("port"))
                targets[key].append(rec)
    if not targets:
        print("no refused connect, send or name lookup")
    for key, recs in sorted(targets.items(), key=str):
        files = collections.Counter(r["where"].split("::")[0] for r in recs)
        threads = collections.Counter(r.get("thread", "?") for r in recs)
        print(f"{key}: {len(recs)} events; threads {dict(threads)}")
        for name, n in files.most_common():
            print(f"    {n:4d}  {name}")
    print("child programs launched:")
    for name, n in spawns.most_common():
        print(f"    {n:4d}  {name}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
