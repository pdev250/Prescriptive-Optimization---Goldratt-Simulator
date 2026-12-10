# CPP_Model — C++/SCIP port of the per-unit MILP (secondary, not the main model)

**Status: the Python per-unit model (`Per_Unit_Model/run_unit_lr.py`) is the main, validated
deliverable. This C++ port is a secondary build-speed extension, not validated for everything,
and is not under active test going forward -- treat the claims below as a snapshot of what was
checked at the time, not a live guarantee (some did not reproduce on retest).**

A from-scratch C++ port of `Per_Unit_Model/unit_model.py` (the non-time-indexed,
per-unit MILP formulation) against SCIP's public C API, built to the same rule as
the Python model: SCIP/MILP only, no CP-SAT, no time-bucketing. Same solver
(SCIP 10.0.2), same formulation, same variable/constraint families — the goal was
a faster *build*, not a different model.

## Layout

```
third_party/json.hpp  nlohmann/json v3.11.3 (single header), for parsing Params-*.json.
                       SCIP itself is NOT in this package: install it (see "Installing SCIP").
src/instance.hpp       Port of engine/gsim_loader.py: Params JSON -> Instance, plus
                        weeks_fixed() and the station_ceiling() demand-backward-pass.
src/unit_bounds.hpp     Port of unit_model.py's unit_bounds(): per-station U/L/T sizing.
src/unit_model.hpp      Port of unit_model.py's build_unit_model(): every variable
                        family (a, S, x/xs/xt, r, sv, y, z) and constraint family.
src/main.cpp            CLI driver mirroring run_unit_lr.py's flags and output format.
data/                   `Params-390_G50at80.json` (the full plant). The LR1-LR14 toy suite lives in `../Toy_Test_Models/`.
tools/make_lr14.py      Generator for the LR14 params file.
Makefile                `make` to build, `make run ARGS="..."`, `make smoketest`.
```

## Installing SCIP

Only the C++ port needs SCIP. The simulator, the Co-Pilot page, the Python code (apart from the
MILP solves), and the reports do not.

**Version used for every proof in this project: SCIP 10.0 (headers tag v10.0.2; the library was the
one bundled in PySCIPOpt 6.3.0, file `libscip-d031042e.so.10.0` on Linux, which reports version 10.0).**
Use SCIP 10.0.x. Other major versions may change the C API and are untested.

Pick one. Which options I tested is stated for each.

1. **Any OS, conda (recommended, easiest).** `conda install -c conda-forge scip=10.0` installs headers
   in `$CONDA_PREFIX/include/scip` and the library in `$CONDA_PREFIX/lib`. The Makefile finds it
   through `CONDA_PREFIX` automatically. (Not tested here: conda was not available.)
2. **Linux, official installer.** Download the SCIP Optimization Suite 10.0.x `.deb`/`.sh` for your
   distribution from https://scipopt.org/ (Download page), then e.g. `sudo apt install ./SCIPOptSuite-10.0.x-Linux-*.deb`.
   Headers go to `/usr/include/scip`, library to `/usr/lib`; the Makefile searches `/usr` and `/usr/local`. (Not tested here.)
3. **macOS, Homebrew.** `brew install scip`, then check `scip --version` says 10.0.x (Homebrew may
   ship a newer major version; if so use option 1 or 5). The Makefile searches `/opt/homebrew` and `/usr/local`. (Not tested here.)
4. **Windows.** Either use conda (option 1) inside an MSYS2/MinGW or Anaconda Prompt, or the official
   installer from scipopt.org, or the MSYS2 route described below. (Windows MSYS2 build with SCIP 10.0.2 was confirmed on 2026-11-27, see below.)
5. **Any OS, from source.** `git clone --branch v10.0.2 https://github.com/scipopt/scip`, then
   `cmake -S scip -B scip/build -DCMAKE_BUILD_TYPE=Release && cmake --build scip/build -j && cmake --install scip/build --prefix $HOME/scip`.
   Then build with `make SCIPDIR=$HOME/scip`. (Not tested here.)
6. **Library from pip, headers from one of the above.** If you only have `pip install pyscipopt`
   (which bundles the library but no headers), the Makefile falls back to that bundled library; you still need the matching
   headers from option 1, 2, 3 or 5. This is the combination used for the proofs here, tested on Linux with headers v10.0.2
   (`make SCIPDIR=<prefix with include/scip/scip.h>` built and gave LR1 880, LR6 595, LR10 720, LR13 1190 optimal).

## Building

How the Makefile finds SCIP: it looks for `include/scip/scip.h` under, in order, `$(SCIPDIR)`, `$(CONDA_PREFIX)`,
`/usr`, `/usr/local`, `/opt/homebrew`; the library (`libscip`) under `lib`, `lib64` or `lib/x86_64-linux-gnu`
of the same prefix; otherwise the library bundled in pyscipopt. If it cannot find the headers it stops and says so.

```
make                    # builds ./unit_lr (searches the places above)
make SCIPDIR=$HOME/scip # or point it at an install prefix explicitly
make run ARGS="--params ../Toy_Test_Models/Params-LR1_base.json --horizon 62 --time 60"
make smoketest          # builds + checks 3 known-optimum cases (880, 720, 708)
```

The exact compile and link commands the Makefile runs (Linux/macOS), for a manual build:

```
g++ -std=c++17 -O2 -Wall -I. -I<prefix>/include -c src/main.cpp -o main.o
g++ main.o -L<prefix>/lib -lscip -Wl,-rpath,<prefix>/lib -o unit_lr
```

### Building on Windows (MSYS2) — confirmed working, 2026-11-27

The `Makefile` above targets a Unix-style build (`.so`, `-rpath`). On native Windows, build by
hand instead — the `.dll` pyscipopt ships has no import library for a C++ linker to use, so one
has to be generated first. One-time setup, in an **MSYS2 UCRT64** terminal:

```
pacman -S --needed mingw-w64-ucrt-x86_64-gcc make mingw-w64-ucrt-x86_64-tools-git
cd /c/Users/<you>/anaconda3/Lib/site-packages/pyscipopt.libs
gendef libscip-<hash>.dll                                     # -> libscip-<hash>.def
dlltool -d libscip-<hash>.def -l libscip.dll.a -D libscip-<hash>.dll
```

(find the exact hash with `find /c/Users/<you> -iname "*scip*.dll"`; also sanity-check the SCIP
version with `python -c "from pyscipopt import Model; print(Model().version())"` (10.0), and use SCIP 10.0.x headers, ideally v10.0.2.)

Then, every time, from `CPP_Model/` in the same MSYS2 terminal:

```
g++ -std=c++17 -O2 -I. -I<scip-prefix>/include -c src/main.cpp -o main.o
g++ main.o "/c/Users/<you>/anaconda3/Lib/site-packages/pyscipopt.libs/libscip.dll.a" -o unit_lr.exe
export PATH="/c/Users/<you>/anaconda3/Lib/site-packages/pyscipopt.libs:$PATH"   # so the .dll resolves at runtime
./unit_lr.exe --params ..\Toy_Test_Models\Params-LR1_base.json --horizon 62 --time 60
```

Two gotchas hit during setup, both already fixed in the source checked in here: `<sys/resource.h>`
(used only for the `--build-only` memory report) doesn't exist on Windows and is now guarded behind
`#if defined(__unix__) || defined(__APPLE__)`; and every created variable is now explicitly released
with `SCIPreleaseVar` before `SCIPfree` (harmless either way, but avoids a wall of "not released"
warnings on exit, which matters once a run creates millions of variables). Also: paste multi-line
command blocks into the MSYS2 terminal **one line at a time** — pasting several lines at once can
inject a stray control character that breaks the first command.

Confirmed end to end: `g++ 16.2.0`, SCIP `10.0.2`, LR1_base H=62 → `objective=880.00`, 52 nodes —
identical to the Linux build and to the Python model.

## Validation

Every one of the 15 documented LR1-LR13 suite configurations (`Per_Unit_Model/run_lr_suite.py`'s
`SUITE` list, including the LR8 cash-override variant) was run through this C++ port and
compared against both the suite's hand-derived expected profit *and* a live run of the actual
Python model (`run_unit_lr.py`) on the same device. All 15 match exactly:

| case | H | expected | C++ result |
|---|---|---|---|
| LR1_base | 57 | 800 | 800.00 ✓ |
| LR1_base | 62 | 880 | 880.00 ✓ (node count 52 — identical to Python's own search tree) |
| LR2_setup | 60 | 800 | 800.00 ✓ |
| LR3_cash | 62 | 800 | 800.00 ✓ (see note below) |
| LR4_fanout | 40 | 450 | 450.00 ✓ |
| LR5_coef | 50 | 990 | 990.00 ✓ |
| LR6_sell_or_continue | 40 | 595 | 595.00 ✓ |
| LR7_rates | 30 | 300 | 300.00 ✓ |
| LR8_diamond_cash | 45 | 540 | 540.00 ✓ |
| LR8_diamond_cash | 45 (cash=10000) | 590 | 590.00 ✓ |
| LR9_edge | 60 | 1170 | 1170.00 ✓ |
| LR10_wip | 30 | 720 | 720.00 ✓ |
| LR11_changeover | 45 | 540 | 540.00 ✓ |
| LR12_setup_diamond | 90 | 1248 | 1248.00 ✓ |
| LR13_multi_setup_cash | 78 | 1190 | 1190.00 ✓ |

On the base case (LR1_base, H=62) the C++ port reproduces not just Python's objective but its
exact branch-and-bound node count (52 nodes, both implementations) — strong evidence the two
constraint matrices are identical, not just their optimal values.

**The cash-timing logic is pinned by this cross-check.** The `y`/`z` indicators (see `unit_model.hpp`)
enforce two cash rules that only the cash-binding cases exercise: (1) a sale must have completed before its
revenue can count against an earlier purchase (`Z(q) - S[e] <= Msale*(1-y)`), and (2) the per-event cash
floor uses a signed big-M term `-Mc*a[e]`. `LR3_cash` separates these rules from the cash-free ceiling
(800 vs 880), so LR3_cash, LR12, and LR13 (the three cases that actually exercise the cash machinery) are
re-verified on every port change, and the C++ and Python results agree exactly.

## LR14_deep_diamond — the new complexity-frontier case

`tools/make_lr14.py` generates a toy case one structural notch past anything in LR1-LR13: a
**two-level** diamond-merge network (two independent machine-pooling decisions in series, not
one) feeding a single bottleneck:

```
A0 (raw) --> A3, B3 (group0, 2 pooled machines)
A3 + B3  --> A6, B6 (group1, 2 pooled machines)   <- the new second pooling level
A6 + B6  --> A9     (group2, 1 machine, bottleneck)
A9       --> demand
```

Because A3/B3 each feed *two* downstream consumers (A6 and B6), this is also the first toy case
to exercise genuine material-routing variables (`r[i,qi,c,k]`, 288 of them at the shipped size) —
every LR1-LR13 case was deliberately structured so routing could be resolved by direct index
matching instead. Scaling this up is not gentle: a cash-free, single-pooling-level case of
similar unit count (LR1, 72 units) solves in under 4 seconds, but an early 105-unit version of
this two-level design didn't close to optimality in 150s even with every tightening flag enabled
— the combinatorics of two independent pooling decisions in series grow much faster than unit
count alone suggests. The shipped size (`--horizon 80`, demand=6, 42 total units, cash loosened
to isolate the scheduling complexity) is the largest version found that reliably proves optimal
in minutes rather than hours:

```
status=optimal  solve≈85-104s  nodes=981  objective=708.00  dual bound=708.00  gap=0.00%
```

confirmed identically by both the Python model (`run_unit_lr.py`, INDEPENDENT CHECK: PASS) and
this C++ port — same node count (981) again. `make smoketest` includes it.

## What is not yet ported

- `extract_and_verify()` (Python's independent replay checker, which re-derives the schedule
  from the solution and cross-checks cash/material balances) has not been ported. `main.cpp`
  reports SCIP's own objective and a basic produced-unit count only. For now, treat a C++ result
  as validated by comparison against the Python model's own `extract_and_verify`-checked output
  (as done for every case above), not as self-certifying.
- The `_lenient_json` fallback (unquoted-key JSON parsing) from `gsim_loader.py` was not ported;
  `instance.hpp` only accepts strict JSON, which every real Params file already is.
- v6 (4 Dec): `--demand-cuts` is removed in both implementations (redundant with the use-once rows).
  The mat-ready readiness floor and the tightened big-Ms are always on in the core model;
  `--no-mat-ready` / `--no-tight-m` remain as debug switches and `--fix-cash` stays opt-in, mirroring Python.

## Speed, so far

No formal head-to-head build-time benchmark against Python has been run yet (that's the natural
next step — same case, same flags, both implementations, wall-clock build time and peak memory
compared directly). Anecdotally every case above built in well under a second in C++, including
the 999-variable LR14 case, which is consistent with the original hypothesis (native variable/
constraint creation should be much cheaper than going through PySCIPOpt's Python/Cython layer
millions of times) but hasn't yet been measured apples-to-apples on a big enough case for the
difference to be conclusive.
