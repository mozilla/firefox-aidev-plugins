---
name: build-task-perf
description: Find out where a Firefox CI build task spends its time and make it faster. Use when asked why a build task or one of its steps (configure, compile, package, package-tests, buildsymbols, upload, check) is slow, to read `profile_run-task-resource-usage.json`, to analyze build step durations from a Redash query, or to measure a change to packaging or to the build's automation steps.
---

# Analyzing the performance of build tasks

For sccache versions, hit rates and cache keys, use the `sccache-update` skill.

## 1. Get the timings

Every build task uploads `public/profile_run-task-resource-usage.json`, a
Firefox Profiler profile with a marker for each step and samples of CPU, disk
and network use. Prefer it to the logs. `scripts/build_steps.py`, in this
skill's base directory, prints the phases and a timeline of the steps that run
after the build:

```sh
python3 -I <skill-dir>/scripts/build_steps.py linux64-opt win64-opt linux64-asan-opt
python3 -I <skill-dir>/scripts/build_steps.py --summary <taskId> <taskId>
```

It takes platforms of the `gecko.v2.<branch>.latest.firefox` index (`--branch`,
default `autoland`), task IDs, or downloaded profiles. To look at one visually,
open it from the task's artifacts in https://profiler.firefox.com.

- Check the `created` column: some platforms rarely build on autoland, so
  their "latest" task can be weeks old and predate recent changes.
- Compare several platforms. Sanitizer builds have much larger packages, and
  the workers don't all have the same number of CPUs.
- One task is an anecdote. For trends, use the Redash query on build step
  durations (https://sql.telemetry.mozilla.org/queries/132838, parameters
  `build_type`, `period`, `repo`) with the in-tree `stmo` skill. It needs a
  Redash API key; without one, sample several tasks with the script.

## 2. Find the critical path

`package`, `package-tests`, `buildsymbols` and `package-generated-sources` are
make targets started together (`build/moz-automation.mk`). `upload` waits for
all of them, then `check` runs. So:

- Only the last of them to finish delays the task. Shortening another one
  saves nothing by itself, except the CPU it takes from the others.
- Durations overlap. Never add them up.
- Within a phase, look for the step that ends last and what it waited for.

## 3. Find what limits the step

Compare the CPU and iowait columns, which are for the whole machine:

| Machine during the step | Likely limit | What helps |
|---|---|---|
| CPU near 100% | compression, or contention with other steps | cheaper compression level, less work |
| CPU low, some iowait | many small reads on a cold disk | overlap it with the build, read in parallel |
| CPU low, no iowait | one single-threaded process | parallelize it, or start it earlier |

These averages include the other steps running at that time. The end of the
timeline, where a single step is left, is the most telling.

Workers read the source tree from a cold disk. A step that opens tens of
thousands of files can take 25s in CI and 1s locally with a warm page cache.
Don't conclude from a fast local run that a step is fast, and don't optimize
its Python code before checking that CPU is what limits it.

## 4. Usual fixes

- **Run it during the build.** A step that only needs the source tree and the
  configured objdir can be a prerequisite of `automation-parallel` in
  `build/moz-automation.mk`, which `client.mk` runs alongside the build. Pass a
  variable through `AUTOMATION_EXTRA_CMDLINE-<step>` so the later target
  doesn't run it again, and keep the dependency for builds outside automation.
- **Remove a dependency** that makes every archive wait for something only one
  of them needs (`testing/testsuite-targets.mk`).
- **Change the compression** (`python/mozbuild/mozbuild/action/package.py`,
  `test_archive.py`). Measure size and time on the real artifact, for a small
  and a large build, with the worker's number of threads. The archive is
  downloaded by many test tasks, so weigh its size too. Shippable builds use
  `--strong-compression`: changing it changes what users download.
- **Add a marker** when a long step is invisible: `$(call BUILDSTATUS,START_x y)`
  and `END_x y`, or `py_action`, which does it already.

## 5. Verify

- Outputs must not change unless intended: compare the generated files before
  and after.
- Check make changes with a dry run in a configured objdir, a scratch one with
  `--enable-artifact-builds` is enough:
  `make -C <objdir> -n automation-parallel MOZ_AUTOMATION=1 MOZ_AUTOMATION_PACKAGE_TESTS=1`,
  and the same for `package-tests`.
- Push the change and its parent to try with the same selection, with
  `--rebuild 3` or more, within a few minutes of each other. Never put
  `DONTBUILD` in the message. Compare medians per platform with
  `build_steps.py --summary <taskIds>`, on the steps you changed and on the end
  of the last packaging phase. The duration of the whole task mostly varies
  with the checkout and the sccache hit rate.
- A step moved into the build must not make `compile` longer.
  Check the misses in `public/cidata/sccache-stats.json` before blaming the
  change: on try, a `gkrust` miss and a few hundred more C++ misses move it by
  minutes. Judge on the platforms whose builds hit the cache fully.
- Try isn't autoland: `buildsymbols` also creates
  `target.crashreporter-symbols-gtest-full.tar.zst` there, which makes it 15 to
  20s longer. It can finish last on try and hide a gain that autoland gets.
  Compare each phase, not only the end of the last one.
- Changing the compression of packages changes their size, which can trigger
  installer size alerts. Say so in the bug.
