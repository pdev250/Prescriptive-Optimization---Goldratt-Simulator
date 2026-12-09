# Makefile for the C++ port of Per_Unit_Model (unit_model.py) against SCIP's C API.
#
# Needs: SCIP 10.0.x installed (headers + shared library). SCIP is NOT shipped in this package; see README.md
# ("Installing SCIP") for Windows, Linux and macOS steps. The proofs in this project used SCIP 10.0 (headers v10.0.2).
#
# Where the Makefile looks (first match wins):
#   1. SCIPDIR=<prefix>            make SCIPDIR=$$HOME/scip        (expects <prefix>/include/scip/scip.h, <prefix>/lib)
#   2. $CONDA_PREFIX               (conda install -c conda-forge scip)
#   3. /usr, /usr/local, /opt/homebrew   (apt/.deb installer, Homebrew)
# Library fallback: if no libscip is found next to the headers, the libscip bundled inside `pip install pyscipopt`
# is used (it is SCIP 10.0.x too); the headers must still come from an installed SCIP of the same version.
#
#   make                 # builds ./unit_lr
#   make run ARGS="--params ../Toy_Test_Models/Params-LR1_base.json --horizon 62 --time 60"
#   make smoketest       # builds + runs the full validated toy suite, compares to known optima

CXX      ?= g++
CXXFLAGS ?= -std=c++17 -O2 -Wall
SCIPROOTS := $(SCIPDIR) $(CONDA_PREFIX) /usr /usr/local /opt/homebrew
SCIPROOT  := $(firstword $(foreach d,$(SCIPROOTS),$(if $(wildcard $(d)/include/scip/scip.h),$(d))))
SCIPINC   := $(SCIPROOT)/include
SCIPLIBS  := $(firstword $(foreach d,$(SCIPROOT)/lib $(SCIPROOT)/lib64 $(SCIPROOT)/lib/x86_64-linux-gnu,$(if $(wildcard $(d)/libscip.*),$(d))))
PYSCIP_LIBS := $(shell python3 -c "import pyscipopt,os; print(os.path.join(os.path.dirname(os.path.dirname(pyscipopt.__file__)),'pyscipopt.libs'))" 2>/dev/null)
# pyscipopt ships libscip under a version-hashed name (libscip-XXXXXXXX.so.N.N), not plain libscip.so.
PYLIBSCIP := $(shell ls $(PYSCIP_LIBS)/libscip*.so* 2>/dev/null | head -1)
ifneq ($(SCIPLIBS),)
LINKLIB  := -L$(SCIPLIBS) -lscip -Wl,-rpath,$(SCIPLIBS)
RUNLIBS  := $(SCIPLIBS)
else
LINKLIB  := $(PYLIBSCIP) -Wl,-rpath,$(PYSCIP_LIBS)
RUNLIBS  := $(PYSCIP_LIBS)
endif

all: unit_lr

unit_lr: src/main.cpp src/unit_model.hpp src/unit_bounds.hpp src/instance.hpp
	@test -n "$(SCIPROOT)" || { echo "ERROR: SCIP headers not found (looked for include/scip/scip.h under: $(SCIPROOTS)). Install SCIP 10.0.x, see README.md 'Installing SCIP', or run: make SCIPDIR=<prefix>"; exit 1; }
	@test -n "$(SCIPLIBS)$(PYLIBSCIP)" || { echo "ERROR: no libscip found. Install SCIP or run: pip install pyscipopt"; exit 1; }
	$(CXX) $(CXXFLAGS) -I. -I$(SCIPINC) -c src/main.cpp -o /tmp/unit_lr_main.o
	$(CXX) /tmp/unit_lr_main.o $(LINKLIB) -o unit_lr

run: unit_lr
	LD_LIBRARY_PATH=$(RUNLIBS) ./unit_lr $(ARGS)

# Validated against Per_Unit_Model/run_unit_lr.py -- see VALIDATION.md for the full cross-check.
smoketest: unit_lr
	@echo "Each line should read status=optimal and match the expected objective."
	@LD_LIBRARY_PATH=$(RUNLIBS) ./unit_lr --params ../Toy_Test_Models/Params-LR1_base.json --horizon 62 --time 60 2>/dev/null | grep -E "^status|^objective"
	@echo "  ^ expect objective=880.00"
	@LD_LIBRARY_PATH=$(RUNLIBS) ./unit_lr --params ../Toy_Test_Models/Params-LR10_wip.json --horizon 30 --time 60 2>/dev/null | grep -E "^status|^objective"
	@echo "  ^ expect objective=720.00"
	@LD_LIBRARY_PATH=$(RUNLIBS) ./unit_lr --params ../Toy_Test_Models/Params-LR14_deep_diamond.json --horizon 80 --time 150 2>/dev/null | grep -E "^status|^objective"
	@echo "  ^ expect objective=708.00 (the new complexity-frontier case)"

clean:
	rm -f unit_lr /tmp/unit_lr_main.o

.PHONY: all run smoketest clean
