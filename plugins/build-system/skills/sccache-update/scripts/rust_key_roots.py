#!/usr/bin/env python3
"""Find the Rust crates whose sccache keys differ between two build logs.

Takes two `public/cidata/sccache.log` files from builds of the same revision
and platform (for instance one per GCP region), pairs every Rust compilation
by crate name and `-C metadata`, and prints:

- how many keys match and differ, for third-party and in-tree crates;
- the root crates: their key differs although every `--extern` they use has
  the same key in both logs. Those are where to look; every other differing
  crate only inherits the difference from one of them.

A root means the content of a dependency differs under an identical key (a
non-deterministic compilation stored first in one bucket and differently in
the other), or that an input sccache hashes but does not log differs, such as
a `CARGO_*` variable.

Usage: rust_key_roots.py A/sccache.log B/sccache.log
"""

import collections
import re
import sys

GET = re.compile(r"\] \[([^\]]+)\]: get_cached_or_compile: \[(.*)\]$")
KEY = re.compile(r"\] \[([^\]]+)\]: Hash key: ([0-9a-f]+)")
EXTERN = re.compile(
    r'"--extern", "[^=]+=[^"]*?-([0-9a-f]{16})\.(?:rlib|rmeta|so|dylib|dll)"'
)
METADATA = re.compile(r'"metadata=([0-9a-f]+)"')
EXTRA = re.compile(r'"extra-filename=-?([0-9a-f]+)"')


def load(path):
    pending = collections.defaultdict(list)
    keys = {}
    with open(path, errors="replace") as f:
        for line in f:
            m = GET.search(line)
            if m:
                crate = m.group(1)
                if not crate.endswith((".o", ".obj")) and "conftest" not in crate:
                    pending[crate].append(m.group(2))
                continue
            m = KEY.search(line)
            if m and pending.get(m.group(1)):
                args = pending[m.group(1)].pop(0)
                meta = METADATA.search(args)
                keys[(m.group(1), meta.group(1) if meta else args)] = (m.group(2), args)
    return keys


def main():
    a, b = load(sys.argv[1]), load(sys.argv[2])
    by_extra = {}
    for k, (_, args) in a.items():
        extra = EXTRA.search(args)
        if extra:
            by_extra[extra.group(1)] = k

    counts = collections.Counter()
    roots = []
    for k, (key, args) in sorted(a.items()):
        if k not in b:
            continue
        origin = "third-party" if "cap-lints" in args else "in-tree"
        same = b[k][0] == key
        counts[(origin, "same" if same else "differ")] += 1
        if same:
            continue
        deps = [by_extra.get(e) for e in EXTERN.findall(args)]
        if all(d in a and d in b and a[d][0] == b[d][0] for d in deps):
            roots.append((k[0], key, b[k][0], sorted(d[0] for d in deps)))

    for (origin, state), n in sorted(counts.items()):
        print(f"{origin:12} {state:7} {n}")
    print()
    print("Root crates (key differs, all --extern keys identical):")
    for crate, ka, kb, deps in roots:
        print(f"  {crate}: {ka[:16]} vs {kb[:16]}, externs: {', '.join(deps) or '-'}")


if __name__ == "__main__":
    main()
