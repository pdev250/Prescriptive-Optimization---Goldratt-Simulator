// main.cpp -- CLI driver mirroring Per_Unit_Model/run_unit_lr.py, for the C++ port.
//   ./unit_lr --params ../Toy_Test_Models/Params-LR1_base.json --horizon 62 --time 150
#include "unit_model.hpp"
#include <scip/scip.h>
#include <iostream>
#include <iomanip>
#include <chrono>
#include <map>
#include <cstring>
#if defined(__unix__) || defined(__APPLE__)
  #include <sys/resource.h>
  #define HAVE_GETRUSAGE 1
#elif defined(_WIN32)
  #include <windows.h>
  #include <psapi.h>
  #define HAVE_WIN32_MEMINFO 1
#endif

using namespace gsim;

struct Args {
    std::string params;
    double horizon = -1;
    double time_limit = 150;
    int slack = 0;
    bool has_fixed = false;
    double fixed = 0;
    bool plain = false;
    bool has_cash = false;
    double cash = 0;
    bool unpooled = false;
    bool mat_ready = true;
    bool tight_m = true;
    bool fix_cash = false;
    bool build_only = false;
    bool prune_arcs = false;
};

static double arg_d(int argc, char** argv, int& i) { return std::stod(argv[++i]); }
static std::string arg_s(int argc, char** argv, int& i) { return std::string(argv[++i]); }

int main(int argc, char** argv) {
    Args a;
    for (int i = 1; i < argc; ++i) {
        std::string k = argv[i];
        if (k == "--params") a.params = arg_s(argc, argv, i);
        else if (k == "--horizon") a.horizon = arg_d(argc, argv, i);
        else if (k == "--time") a.time_limit = arg_d(argc, argv, i);
        else if (k == "--slack") a.slack = (int)arg_d(argc, argv, i);
        else if (k == "--fixed") { a.has_fixed = true; a.fixed = arg_d(argc, argv, i); }
        else if (k == "--plain") a.plain = true;
        else if (k == "--cash") { a.has_cash = true; a.cash = arg_d(argc, argv, i); }
        else if (k == "--unpooled") a.unpooled = true;
        else if (k == "--mat-ready") a.mat_ready = true;          // no-op: core since v6
        else if (k == "--no-mat-ready") { a.mat_ready = false; a.tight_m = false; }   // reference/ablation
        else if (k == "--tight-m") a.tight_m = true;              // no-op: core since v6
        else if (k == "--no-tight-m") a.tight_m = false;          // reference/ablation
        else if (k == "--fix-cash") a.fix_cash = true;
        else if (k == "--build-only") a.build_only = true;
        else if (k == "--prune-arcs") a.prune_arcs = true;
        else { std::cerr << "unknown arg: " << k << "\n"; return 2; }
    }
    if (a.params.empty() || a.horizon < 0) { std::cerr << "usage: --params FILE --horizon H [--time T] ...\n"; return 2; }

    auto releaseAll = [](SCIP* s, ModelData& d) {
        for (SCIP_VAR* v : d.all_vars) SCIPreleaseVar(s, &v);
    };

    Instance inst = load_param(a.params);
    if (a.has_cash) inst.init_cash = a.cash;

    auto t0 = std::chrono::steady_clock::now();
    BuildOptions opt;
    opt.slack = a.slack;
    opt.has_fixed_override = a.has_fixed; opt.fixed_override = a.fixed;
    opt.pooled = !a.unpooled;
    opt.prune_arcs = a.prune_arcs;
    opt.mat_ready = a.mat_ready;
    opt.tight_m = a.tight_m;
    opt.fix_cash = a.fix_cash;
    opt.time_limit = a.time_limit;
    opt.cash_override = a.has_cash ? a.cash : -1;

    auto [scip, d] = build_unit_model(inst, a.horizon, opt);
    double build_s = std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count();

    // basename of params path
    std::string base = a.params;
    { auto p = base.find_last_of('/'); if (p != std::string::npos) base = base.substr(p + 1); }

    int nvars = SCIPgetNVars(scip);
    int nbin = SCIPgetNBinVars(scip);
    int ncons = SCIPgetNConss(scip);
    std::cout << base << "  H=" << a.horizon << "  init_cash=" << inst.init_cash << "\n";
    std::cout << "model: " << nvars << " vars (" << nbin << " binary), " << ncons
              << " constraints, built in " << std::fixed << std::setprecision(1) << build_s << "s\n";

    // variable breakdown by category (prefix before first '_')
    std::map<std::string, int, std::greater<std::string>> dummy;  // placeholder, real sort below
    std::unordered_map<std::string, int> cat;
    SCIP_VAR** vars = SCIPgetVars(scip);
    for (int i = 0; i < nvars; ++i) {
        std::string name = SCIPvarGetName(vars[i]);
        auto p = name.find('_');
        std::string c = (p == std::string::npos) ? name : name.substr(0, p);
        cat[c]++;
    }
    std::vector<std::pair<std::string,int>> catv(cat.begin(), cat.end());
    std::sort(catv.begin(), catv.end(), [](auto& x, auto& y){ return x.second > y.second; });
    std::cout << "  variable breakdown by category: {";
    for (size_t i = 0; i < catv.size(); ++i) {
        std::cout << "'" << catv[i].first << "': " << catv[i].second;
        if (i + 1 < catv.size()) std::cout << ", ";
    }
    std::cout << "}\n";

    if (a.build_only) {
#ifdef HAVE_GETRUSAGE
        struct rusage ru; getrusage(RUSAGE_SELF, &ru);
        std::cout << "peak memory after build: " << std::fixed << std::setprecision(2)
                  << (ru.ru_maxrss / 1048576.0) << " GB\n";
#elif defined(HAVE_WIN32_MEMINFO)
        PROCESS_MEMORY_COUNTERS_EX pmc;
        pmc.cb = sizeof(pmc);
        if (GetProcessMemoryInfo(GetCurrentProcess(), (PROCESS_MEMORY_COUNTERS*)&pmc, sizeof(pmc))) {
            std::cout << "peak memory after build: " << std::fixed << std::setprecision(2)
                      << (pmc.PeakWorkingSetSize / 1073741824.0) << " GB (peak working set)\n";
        } else {
            std::cout << "peak memory: GetProcessMemoryInfo failed\n";
        }
#else
        std::cout << "peak memory: unavailable on this platform\n";
#endif
        std::cout << "build-only: stopping before solve\n";
        releaseAll(scip, d);
        SCIPfree(&scip);
        return 0;
    }

    std::cout << "unit counts U: {";
    { bool first = true; for (auto const& s : d.stations) { if (!first) std::cout << ", "; std::cout << "'" << s << "': " << d.U[s]; first = false; } }
    std::cout << "} | lead L: {";
    { bool first = true; for (auto const& s : d.stations) { if (!first) std::cout << ", "; std::cout << "'" << s << "': " << d.L[s]; first = false; } }
    std::cout << "} | tail T: {";
    { bool first = true; for (auto const& s : d.stations) { if (!first) std::cout << ", "; std::cout << "'" << s << "': " << d.T[s]; first = false; } }
    std::cout << "}\n";

    if (!a.plain) {
        SCIP_OK_OR_THROW(SCIPsetHeuristics(scip, SCIP_PARAMSETTING_AGGRESSIVE, TRUE));
        for (int u = 0; u < (int)d.a_var.size(); ++u)
            SCIP_OK_OR_THROW(SCIPchgVarBranchPriority(scip, d.a_var[u], 100));
    }
    std::cout << "SCIP settings: " << (a.plain ? "DEFAULT" : "aggressive heuristics + branch priority on existence vars") << "\n";
    SCIP_OK_OR_THROW(SCIPsetRealParam(scip, "limits/time", a.time_limit));
    SCIP_OK_OR_THROW(SCIPsetRealParam(scip, "limits/gap", 0.0));
    SCIP_OK_OR_THROW(SCIPsetIntParam(scip, "display/verblevel", 0));

    auto t1 = std::chrono::steady_clock::now();
    SCIP_OK_OR_THROW(SCIPsolve(scip));
    double solve_s = std::chrono::duration<double>(std::chrono::steady_clock::now() - t1).count();

    SCIP_STATUS status = SCIPgetStatus(scip);
    const char* status_name = "unknown";
    switch (status) {
        case SCIP_STATUS_OPTIMAL: status_name = "optimal"; break;
        case SCIP_STATUS_TIMELIMIT: status_name = "timelimit"; break;
        case SCIP_STATUS_INFEASIBLE: status_name = "infeasible"; break;
        case SCIP_STATUS_MEMLIMIT: status_name = "memlimit"; break;
        default: status_name = "other"; break;
    }
    std::cout << "status=" << status_name << "  solve=" << std::fixed << std::setprecision(1) << solve_s
              << "s  nodes=" << SCIPgetNNodes(scip) << "\n";

    int nsols = SCIPgetNSols(scip);
    if (nsols == 0) {
        std::cout << "no solution found\n";
        releaseAll(scip, d);
        SCIPfree(&scip);
        return 1;
    }
    SCIP_SOL* sol = SCIPgetBestSol(scip);
    double objval = SCIPgetSolOrigObj(scip, sol);   // includes the -fixed offset via SCIPaddOrigObjoffset
    double dual = SCIPgetDualbound(scip);
    std::cout << "objective=" << std::fixed << std::setprecision(2) << objval
              << "  dual bound=" << dual
              << "  gap=" << std::setprecision(2) << (SCIPgetGap(scip) * 100) << "%\n";

    // minimal replay: report sold units + which a[] are on, without the full extract_and_verify port
    long long sold_units = 0;
    for (int u = 0; u < (int)d.a_var.size(); ++u)
        if (SCIPgetSolVal(scip, sol, d.a_var[u]) > 0.5) sold_units++;
    std::cout << "units produced (a=1): " << sold_units << " / " << d.a_var.size() << " candidate units\n";
    std::cout << "NOTE: independent replay checker (extract_and_verify) not yet ported -- "
                 "this objective is SCIP's own solution value only.\n";

    releaseAll(scip, d);
    SCIPfree(&scip);
    return 0;
}
