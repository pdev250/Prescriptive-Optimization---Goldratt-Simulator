// unit_model.hpp -- C++ port of Per_Unit_Model/unit_model.py's build_unit_model().
// Faithful, section-for-section port against the SCIP C API (same solver, same version as the
// Python PySCIPOpt build). Every unit (station,j) gets a flat integer id (uidx) so the millions
// of arc/cash variables are built with array indexing, not string- or tuple-keyed maps -- that
// indexing choice is the main reason this should out-build the Python version, not anything about
// the model itself (the model is identical).
#pragma once
#include "instance.hpp"
#include "unit_bounds.hpp"
#include <scip/scip.h>
#include <scip/scipdefplugins.h>
#include <vector>
#include <unordered_map>
#include <map>
#include <string>
#include <cmath>
#include <algorithm>
#include <stdexcept>
#include <cstdio>

namespace gsim {

constexpr double EPS = 1e-6;
constexpr double DELTA = 1e-3;

#define SCIP_OK_OR_THROW(x) do { SCIP_RETCODE _rc = (x); if (_rc != SCIP_OKAY) throw std::runtime_error("SCIP error " + std::to_string((int)_rc) + " at " __FILE__ ":" + std::to_string(__LINE__)); } while (0)

struct BuildOptions {
    double slack = 0;
    bool has_fixed_override = false;
    double fixed_override = 0.0;
    bool pooled = true;
    bool mcut = true;
    bool prune_arcs = false;
    bool mat_ready = true;    // CORE since v6 (earliest-start lower bounds as plain variable bounds)
    bool tight_m = true;      // CORE since v6 (big-M derived from variable bounds); requires mat_ready
    bool fix_cash = false;
    bool build_only = false;
    double time_limit = -1;   // seconds, -1 = no limit
    double cash_override = -1; // -1 = use inst.init_cash
};

struct ModelData {
    const Instance* inst;
    double H;
    std::vector<std::string> stations;          // topo order
    std::unordered_map<std::string, long long> U;
    std::unordered_map<std::string, double> L, T;

    // flat unit indexing
    std::unordered_map<std::string, std::vector<int>> uid;   // station -> [uidx for j=0..U[s]-1]
    std::vector<std::string> unit_station;                   // uidx -> station id
    std::vector<int> unit_j;                                 // uidx -> j
    std::vector<SCIP_VAR*> a_var, S_var;                     // uidx -> variable
    std::vector<double> unit_proc;                           // uidx -> proc(station)

    std::set<std::string> ordered;               // single-consumer nodes needing no r-variable
    double fixed = 0.0;
    double init_cash_used = 0.0;
    bool cash_can_bind = false;
    long long n_vars = 0, n_cons = 0;
    std::vector<SCIP_VAR*> all_vars;   // every variable created, for a clean SCIPreleaseVar pass before SCIPfree
};

inline int unit_index(const ModelData& d, const std::string& s, int j) {
    return d.uid.at(s)[j];
}

inline double Zval_expr_coeff(const ModelData& d, int uidx) { return d.unit_proc[uidx]; }

// --------------------------------------------------------------------------------- build
inline std::pair<SCIP*, ModelData> build_unit_model(const Instance& inst, double H, const BuildOptions& opt) {
    for (auto const& [id, rm] : inst.raws)
        if (rm.stock != 0) throw std::runtime_error("opening raw stock not supported yet");

    Bounds b = unit_bounds(inst, H);
    for (auto const& s : b.stations)
        if (inst.stations.at(s).proc <= 0) throw std::runtime_error("zero-processing stations not supported");

    std::set<std::string> keep(b.stations.begin(), b.stations.end());

    ModelData d;
    d.inst = &inst; d.H = H; d.stations = b.stations; d.L = b.L; d.T = b.T;
    d.U = b.U;
    if (opt.slack != 0)
        for (auto& [s, u] : d.U) u += (long long)opt.slack;

    SCIP* scip = nullptr;
    SCIP_OK_OR_THROW(SCIPcreate(&scip));
    SCIP_OK_OR_THROW(SCIPincludeDefaultPlugins(scip));
    SCIP_OK_OR_THROW(SCIPcreateProbBasic(scip, "unit_model"));
    SCIP_OK_OR_THROW(SCIPsetObjsense(scip, SCIP_OBJSENSE_MAXIMIZE));
    if (opt.time_limit > 0)
        SCIP_OK_OR_THROW(SCIPsetRealParam(scip, "limits/time", opt.time_limit));

    auto addVarBin = [&](const std::string& name) -> SCIP_VAR* {
        SCIP_VAR* v;
        SCIP_OK_OR_THROW(SCIPcreateVarBasic(scip, &v, name.c_str(), 0.0, 1.0, 0.0, SCIP_VARTYPE_BINARY));
        SCIP_OK_OR_THROW(SCIPaddVar(scip, v));
        d.n_vars++;
        d.all_vars.push_back(v);
        return v;
    };
    auto addVarCont = [&](const std::string& name, double lb, double ub) -> SCIP_VAR* {
        SCIP_VAR* v;
        SCIP_OK_OR_THROW(SCIPcreateVarBasic(scip, &v, name.c_str(), lb, ub, 0.0, SCIP_VARTYPE_CONTINUOUS));
        SCIP_OK_OR_THROW(SCIPaddVar(scip, v));
        d.n_vars++;
        d.all_vars.push_back(v);
        return v;
    };
    // >= constraint:  sum(coef*var) >= rhs   (lhs=rhs, rhs=+inf)
    auto addGE = [&](std::vector<SCIP_VAR*>& vars, std::vector<double>& vals, double rhs, const std::string& name) {
        SCIP_CONS* c;
        SCIP_OK_OR_THROW(SCIPcreateConsBasicLinear(scip, &c, name.c_str(), (int)vars.size(), vars.data(), vals.data(), rhs, SCIPinfinity(scip)));
        SCIP_OK_OR_THROW(SCIPaddCons(scip, c));
        SCIP_OK_OR_THROW(SCIPreleaseCons(scip, &c));
        d.n_cons++;
    };
    auto addLE = [&](std::vector<SCIP_VAR*>& vars, std::vector<double>& vals, double rhs, const std::string& name) {
        SCIP_CONS* c;
        SCIP_OK_OR_THROW(SCIPcreateConsBasicLinear(scip, &c, name.c_str(), (int)vars.size(), vars.data(), vals.data(), -SCIPinfinity(scip), rhs));
        SCIP_OK_OR_THROW(SCIPaddCons(scip, c));
        SCIP_OK_OR_THROW(SCIPreleaseCons(scip, &c));
        d.n_cons++;
    };
    auto addEQ = [&](std::vector<SCIP_VAR*>& vars, std::vector<double>& vals, double rhs, const std::string& name) {
        SCIP_CONS* c;
        SCIP_OK_OR_THROW(SCIPcreateConsBasicLinear(scip, &c, name.c_str(), (int)vars.size(), vars.data(), vals.data(), rhs, rhs));
        SCIP_OK_OR_THROW(SCIPaddCons(scip, c));
        SCIP_OK_OR_THROW(SCIPreleaseCons(scip, &c));
        d.n_cons++;
    };

    // ============================================================= earliest-start bounds ready[s][j] (CORE)
    // See unit_model.py for the derivation: lead L, machine chain (mcut), initial group setup, and the material COUNTING argument.
    if (opt.tight_m && !opt.mat_ready) throw std::runtime_error("tight_m requires mat_ready");
    if (opt.mat_ready && !opt.mcut) throw std::runtime_error("mat_ready requires mcut");
    std::unordered_map<std::string, std::vector<double>> ready_sj;
    for (auto const& s : d.stations) {
        int Mg = inst.groups.at(inst.stations.at(s).group).machines;
        double proc_ = inst.stations.at(s).proc;
        auto& v = ready_sj[s]; v.resize(d.U[s]);
        for (long long j = 0; j < d.U[s]; ++j) v[j] = opt.mcut ? (d.L[s] + (double)(j / Mg) * proc_) : d.L[s];
    }
    if (opt.mat_ready) {
        for (auto const& s : d.stations) {
            const Station& st = inst.stations.at(s);
            for (long long j = 0; j < d.U[s]; ++j) {
                double best = std::max(ready_sj[s][j], st.setup);
                for (auto const& [i_, coef_] : st.inputs) {
                    if (!inst.stations.count(i_) || !keep.count(i_)) continue;
                    long long m_ = coef_ * (j + 1) - (long long)std::llround(inst.stations.at(i_).wip) - 1;
                    if (m_ < 0) continue;
                    if (m_ >= d.U[i_]) { m_ = d.U[i_] - 1; if (m_ < 0) continue; }
                    best = std::max(best, ready_sj[i_][m_] + inst.stations.at(i_).proc);
                }
                ready_sj[s][j] = best;
            }
        }
    }
    std::vector<double> lbS, ubS;     // actual variable bounds of S, by uidx
    auto Mbox = [&](double x) { return opt.tight_m ? std::max(0.0, x) : H; };

    // ============================================================= unit variables (a, S)
    long long total_units = 0;
    for (auto const& s : d.stations) total_units += d.U[s];
    d.unit_station.reserve(total_units);
    d.unit_j.reserve(total_units);
    d.a_var.reserve(total_units);
    d.S_var.reserve(total_units);
    d.unit_proc.reserve(total_units);

    for (auto const& s : d.stations) {
        const Station& st = inst.stations.at(s);
        long long Us = d.U[s];
        std::vector<int>& idxs = d.uid[s];
        idxs.resize(Us);
        for (long long j = 0; j < Us; ++j) {
            int uidx = (int)d.unit_station.size();
            idxs[j] = uidx;
            d.unit_station.push_back(s);
            d.unit_j.push_back((int)j);
            d.unit_proc.push_back(st.proc);
            SCIP_VAR* av = addVarBin("a_" + s + "_" + std::to_string(j));
            double ub = std::max(0.0, H - d.T[s] - st.proc);
            double lbv = 0.0;
            if (opt.mat_ready) {
                lbv = std::min(ready_sj[s][j], ub);
                if (ready_sj[s][j] > ub + EPS) SCIP_OK_OR_THROW(SCIPchgVarUb(scip, av, 0.0));   // unit can never exist
            }
            lbS.push_back(lbv); ubS.push_back(ub);
            SCIP_VAR* Sv = addVarCont("S_" + s + "_" + std::to_string(j), lbv, ub);
            d.a_var.push_back(av);
            d.S_var.push_back(Sv);
            // reference mode only: S[s,j] >= L[s]*a[s,j]  (with mat_ready this is a plain variable bound)
            if (!opt.mat_ready) { std::vector<SCIP_VAR*> vs = {Sv, av}; std::vector<double> vl = {1.0, -d.L[s]}; addGE(vs, vl, 0.0, "lead_" + s + "_" + std::to_string(j)); }
            if (j > 0) {
                int prev = idxs[j - 1];
                { std::vector<SCIP_VAR*> vs = {av, d.a_var[prev]}; std::vector<double> vl = {1.0, -1.0}; addLE(vs, vl, 0.0, "order_a_" + s + "_" + std::to_string(j)); }
                { std::vector<SCIP_VAR*> vs = {Sv, d.S_var[prev]}; std::vector<double> vl = {1.0, -1.0}; addGE(vs, vl, 0.0, "order_S_" + s + "_" + std::to_string(j)); }
            }
        }
    }

    // ============================================================= M-cut (machine pooling)
    if (opt.mcut) {
        for (auto const& s : d.stations) {
            int Mg = inst.groups.at(inst.stations.at(s).group).machines;
            long long Us = d.U[s];
            const std::vector<int>& idxs = d.uid[s];
            for (long long j = Mg; j < Us; ++j) {
                // S[j] >= S[j-Mg] + proc - H*(1-a[j])  <=>  S[j] - S[j-Mg] + H*a[j] >= proc - ... wait rearrange:
                // S[j] - S[j-Mg] + H*a[j] >= proc_s + H  is WRONG. Rearранging properly below.
                int uj = idxs[j], ujm = idxs[j - Mg];
                double proc_s = inst.stations.at(s).proc;
                // S[j] - S[j-Mg] - proc_s + H*a[j] >= 0   (since -H*(1-a)= -H + H*a, move to lhs: S[j]-S[j-Mg] >= proc - H + H*a[j])
                double Mm = Mbox(ubS[ujm] + proc_s - lbS[uj]);       // S[j] >= S[j-M]+p unless a[j]=0
                if (Mm > 0) {
                    std::vector<SCIP_VAR*> vs = {d.S_var[uj], d.S_var[ujm], d.a_var[uj]};
                    std::vector<double> vl = {1.0, -1.0, -Mm};
                    addGE(vs, vl, proc_s - Mm, "mcut_" + s + "_" + std::to_string(j));
                }   // Mm == 0: holds on the whole variable box, redundant
            }
        }
    }

    // ready[] by uidx (used by prune_arcs / routing pruning)
    std::unordered_map<int, double> ready;
    for (auto const& s : d.stations)
        for (long long j = 0; j < d.U[s]; ++j) ready[d.uid[s][j]] = ready_sj[s][j];
    auto est = [&](int uidx) { return lbS[uidx]; };
    auto lst = [&](int uidx) { return ubS[uidx]; };

    // ============================================================= supply lists (opening WIP + production)
    struct SupplyUnit { bool wip; SCIP_VAR* ex; int uidx; };  // ex==nullptr means constant 1 (WIP)
    std::unordered_map<std::string, std::vector<SupplyUnit>> supply;
    for (auto const& s : d.stations) {
        std::vector<SupplyUnit> lst_;
        long long wipn = (long long)std::llround(inst.stations.at(s).wip);
        for (long long k = 0; k < wipn; ++k) lst_.push_back({true, nullptr, -1});
        for (long long j = 0; j < d.U[s]; ++j) lst_.push_back({false, d.a_var[d.uid[s][j]], d.uid[s][j]});
        supply[s] = std::move(lst_);
    }

    // ============================================================= material routing (r, sv)
    std::set<std::string> sources;
    for (auto const& [dd, p] : inst.products) for (auto const& s : p.sources) sources.insert(s);
    std::set<std::string>& ordered = d.ordered;
    for (auto const& i : d.stations) {
        if (sources.count(i)) continue;
        int nconsumers = 0;
        if (inst.consumers.count(i))
            for (auto const& [c, _] : inst.consumers.at(i)) if (keep.count(c)) nconsumers++;
        if (nconsumers == 1) ordered.insert(i);
    }

    std::unordered_map<std::string, double> latest_start;
    for (auto const& c : d.stations)
        latest_start[c] = std::max(0.0, H - d.T[c] - inst.stations.at(c).proc);

    // r[i][qi][c][k] -> var ; sv[i][qi][d] -> var.  Keyed by (i,qi) -> small map, since i,qi pairs are
    // few relative to arcs (bounded by total production units + wip, not by their arc fan-out).
    std::map<std::pair<std::string,int>, std::map<std::pair<std::string,int>, SCIP_VAR*>> r;   // (i,qi) -> (c,k) -> var
    std::map<std::pair<std::string,int>, std::map<std::string, SCIP_VAR*>> sv;                 // (i,qi) -> d -> var

    for (auto const& i : d.stations) {
        if (ordered.count(i)) continue;
        auto& sup = supply[i];
        for (int qi = 0; qi < (int)sup.size(); ++qi) {
            SupplyUnit& q = sup[qi];
            double q_ready = q.wip ? 0.0 : (ready[q.uidx] + inst.stations.at(d.unit_station[q.uidx]).proc);
            std::vector<SCIP_VAR*> use;
            if (inst.consumers.count(i)) {
                for (auto const& [c, coef] : inst.consumers.at(i)) {
                    if (!keep.count(c)) continue;
                    if (opt.prune_arcs && q_ready > latest_start[c] + EPS) continue;
                    for (long long k = 0; k < d.U[c]; ++k) {
                        SCIP_VAR* v = addVarBin("r_" + i + "_" + std::to_string(qi) + "_" + c + "_" + std::to_string(k));
                        r[{i, qi}][{c, (int)k}] = v;
                        use.push_back(v);
                        if (!q.wip) {
                            // Z(q) - S[c,k] <= H*(1-v)  <=>  Z - S + H*v <= H
                            int ck = d.uid[c][k];
                            std::vector<SCIP_VAR*> vs = {d.S_var[q.uidx], d.S_var[ck], v};
                            double Mr = Mbox(ubS[q.uidx] + d.unit_proc[q.uidx] - lbS[ck]);
                            std::vector<double> vl = {1.0, -1.0, Mr};
                            // Z(q) = S[q] + proc(q); so S[q] - S[ck] + Mr*v <= Mr - proc(q)
                            addLE(vs, vl, Mr - inst.stations.at(d.unit_station[q.uidx]).proc, "matZ_" + i + "_" + std::to_string(qi) + "_" + c + "_" + std::to_string(k));
                        }
                    }
                }
            }
            for (auto const& [dd, p] : inst.products) {
                bool is_source = false;
                for (auto const& src : p.sources) if (src == i) { is_source = true; break; }
                if (!is_source) continue;
                SCIP_VAR* v = addVarBin("sv_" + i + "_" + std::to_string(qi) + "_" + dd);
                sv[{i, qi}][dd] = v;
                use.push_back(v);
            }
            if (!use.empty()) {
                // sum(use) <= q.ex   (q.ex is a var for production units, or constant 1 for WIP)
                if (q.wip) {
                    std::vector<double> vl(use.size(), 1.0);
                    addLE(use, vl, 1.0, "useonce_" + i + "_" + std::to_string(qi));
                } else {
                    std::vector<SCIP_VAR*> vs = use; vs.push_back(q.ex);
                    std::vector<double> vl(use.size(), 1.0); vl.push_back(-1.0);
                    addLE(vs, vl, 0.0, "useonce_" + i + "_" + std::to_string(qi));
                }
            }
        }
    }
    for (auto const& c : d.stations) {
        for (long long k = 0; k < d.U[c]; ++k) {
            int ck = d.uid[c][k];
            for (auto const& [i, coef] : inst.stations.at(c).inputs) {
                if (!keep.count(i)) continue;
                if (ordered.count(i)) {
                    for (int t = 0; t < coef; ++t) {
                        long long idx = k * (long long)coef + t;
                        if (idx >= (long long)supply[i].size()) {
                            std::vector<SCIP_VAR*> vs = {d.a_var[ck]};
                            std::vector<double> vl = {1.0};
                            addEQ(vs, vl, 0.0, "noSupply_" + c + "_" + std::to_string(k));
                            continue;
                        }
                        SupplyUnit& q = supply[i][idx];
                        if (!q.wip) {
                            { std::vector<SCIP_VAR*> vs = {d.a_var[ck], q.ex}; std::vector<double> vl = {1.0, -1.0}; addLE(vs, vl, 0.0, "ordEx_" + c + "_" + std::to_string(k)); }
                            {
                                std::vector<SCIP_VAR*> vs = {d.S_var[q.uidx], d.S_var[ck], d.a_var[ck]};
                                double Mo = Mbox(ubS[q.uidx] + d.unit_proc[q.uidx] - lbS[ck]);
                                std::vector<double> vl = {1.0, -1.0, Mo};
                                addLE(vs, vl, Mo - inst.stations.at(d.unit_station[q.uidx]).proc, "ordZ_" + c + "_" + std::to_string(k));
                            }
                        }
                    }
                } else {
                    std::vector<SCIP_VAR*> vs;
                    for (int qi = 0; qi < (int)supply[i].size(); ++qi) {
                        auto itc = r.find({i, qi});
                        if (itc == r.end()) continue;
                        auto itk = itc->second.find({c, (int)k});
                        if (itk == itc->second.end()) continue;
                        vs.push_back(itk->second);
                    }
                    std::vector<SCIP_VAR*> full = vs; full.push_back(d.a_var[ck]);
                    std::vector<double> vl(vs.size(), 1.0); vl.push_back(-(double)coef);
                    addEQ(full, vl, 0.0, "matmatch_" + c + "_" + std::to_string(k));
                }
            }
        }
    }
    for (auto const& [dd, p] : inst.products) {
        std::vector<SCIP_VAR*> vs;
        for (auto const& [key, m_] : sv)
            if (m_.count(dd)) vs.push_back(m_.at(dd));
        if (!vs.empty()) {
            std::vector<double> vl(vs.size(), 1.0);
            addLE(vs, vl, p.demand, "demand_" + dd);
        }
    }

    // ============================================================= machines as vehicles (arcs)
    std::map<int, std::vector<int>> ops_of_group;   // group -> uidx list
    for (auto const& s : d.stations) {
        int g = inst.stations.at(s).group;
        for (long long j = 0; j < d.U[s]; ++j) ops_of_group[g].push_back(d.uid[s][j]);
    }

    // xs[g][mi][v], xt[g][mi][v] ; x stored via adjacency: incoming[v] / outgoing[u] per (g,mi)
    std::map<std::tuple<int,int,int>, SCIP_VAR*> xs_map, xt_map;  // (g,mi,v) -> var

    for (auto const& [g, ops] : ops_of_group) {
        int M = inst.groups.at(g).machines;
        std::vector<int> copies = opt.pooled ? std::vector<int>{0} : [&]{ std::vector<int> c(M); for (int i=0;i<M;i++) c[i]=i; return c; }();

        // incoming[mi][v] = list of (u, xvar) ; outgoing[mi][u] = list of (v, xvar)
        std::vector<std::unordered_map<int, std::vector<std::pair<int, SCIP_VAR*>>>> incoming(copies.size()), outgoing(copies.size());

        for (size_t ci = 0; ci < copies.size(); ++ci) {
            int mi = copies[ci];
            for (int v : ops) {
                const std::string& vs_station = d.unit_station[v];
                double setup_v = inst.stations.at(vs_station).setup;
                SCIP_VAR* xsv = addVarBin("xs_" + std::to_string(g) + "_" + std::to_string(mi) + "_" + vs_station + "_" + std::to_string(d.unit_j[v]));
                SCIP_VAR* xtv = addVarBin("xt_" + std::to_string(g) + "_" + std::to_string(mi) + "_" + vs_station + "_" + std::to_string(d.unit_j[v]));
                xs_map[{g, mi, v}] = xsv;
                xt_map[{g, mi, v}] = xtv;
                double Mx = Mbox(setup_v - lbS[v]);
                if (setup_v > 0 && Mx > 0) {
                    // S[v] >= setup_v - H*(1-xs)  <=>  S[v] + H*xs >= setup_v - H + H = setup_v ... rearrange:
                    // S[v] - (-H)*xs >= setup_v - H  =>  S[v] + H*xs >= setup_v   (since -H*(1-xs) = -H+H*xs, move: S>= setup-H+H*xs => S - H*xs >= setup-H => S+H*xs>=setup when xs=1 gives S>=setup-H+H=setup; when xs=0 gives S>=setup-H (vacuous since S>=0>setup-H for reasonable H). So: S - H*xs >= setup_v - H.
                    std::vector<SCIP_VAR*> vv = {d.S_var[v], xsv};
                    std::vector<double> vl = {1.0, -Mx};
                    addGE(vv, vl, setup_v - Mx, "xs_setup_" + std::to_string(g) + "_" + std::to_string(mi) + "_" + vs_station + "_" + std::to_string(d.unit_j[v]));
                }
            }
            for (int u : ops) {
                const std::string& us = d.unit_station[u];
                for (int v : ops) {
                    if (u == v) continue;
                    const std::string& vs_ = d.unit_station[v];
                    if (us == vs_ && d.unit_j[u] > d.unit_j[v]) continue;
                    double setup = (us == vs_) ? 0.0 : inst.stations.at(vs_).setup;
                    if (opt.prune_arcs) {
                        double earliest_ready = ready[u] + d.unit_proc[u] + setup;
                        double latest_v_start = std::max(0.0, H - d.T[vs_] - d.unit_proc[v]);
                        if (earliest_ready > latest_v_start + EPS) continue;
                    }
                    SCIP_VAR* xv = addVarBin("x_" + std::to_string(g) + "_" + std::to_string(mi) + "_" + us + "_" + std::to_string(d.unit_j[u]) + "_" + vs_ + "_" + std::to_string(d.unit_j[v]));
                    double Marc = Mbox(lst(u) + d.unit_proc[u] + setup - est(v));
                    // S[v] - S[u] - proc(u) - setup >= -Marc*(1-xv)  <=>  S[v]-S[u]-Marc*xv >= proc(u)+setup-Marc
                    std::vector<SCIP_VAR*> vv = {d.S_var[v], d.S_var[u], xv};
                    std::vector<double> vl = {1.0, -1.0, -Marc};
                    addGE(vv, vl, d.unit_proc[u] + setup - Marc, "arc_" + std::to_string(g) + "_" + std::to_string(mi) + "_" + us + "_" + std::to_string(d.unit_j[u]) + "_" + vs_ + "_" + std::to_string(d.unit_j[v]));
                    incoming[ci][v].push_back({u, xv});
                    outgoing[ci][u].push_back({v, xv});
                }
            }
            if (opt.pooled) {
                std::vector<SCIP_VAR*> vs; for (int v : ops) vs.push_back(xs_map[{g, 0, v}]);
                std::vector<double> vl(vs.size(), 1.0);
                addLE(vs, vl, (double)M, "oneroute_" + std::to_string(g));
            } else {
                std::vector<SCIP_VAR*> vs; for (int v : ops) vs.push_back(xs_map[{g, mi, v}]);
                std::vector<double> vl(vs.size(), 1.0);
                addLE(vs, vl, 1.0, "onestart_" + std::to_string(g) + "_" + std::to_string(mi));
                for (int v : ops) {
                    // flow conservation: xs[v] + sum(incoming) == xt[v] + sum(outgoing)
                    std::vector<SCIP_VAR*> fv = {xs_map[{g,mi,v}], xt_map[{g,mi,v}]};
                    std::vector<double> fl = {1.0, -1.0};
                    for (auto const& [u, xv] : incoming[ci][v]) { fv.push_back(xv); fl.push_back(1.0); }
                    for (auto const& [w, xv] : outgoing[ci][v]) { fv.push_back(xv); fl.push_back(-1.0); }
                    addEQ(fv, fl, 0.0, "flow_" + std::to_string(g) + "_" + std::to_string(mi) + "_" + std::to_string(v));
                }
            }
        }
        // every existing unit on exactly one route (sum over copies)
        for (int v : ops) {
            {
                std::vector<SCIP_VAR*> vv = {d.a_var[v]};
                std::vector<double> vl = {-1.0};
                for (size_t ci = 0; ci < copies.size(); ++ci) {
                    int mi = copies[ci];
                    vv.push_back(xs_map[{g, mi, v}]); vl.push_back(1.0);
                    for (auto const& [u, xv] : incoming[ci][v]) { vv.push_back(xv); vl.push_back(1.0); }
                }
                addEQ(vv, vl, 0.0, "onroute_in_" + std::to_string(g) + "_" + std::to_string(v));
            }
            {
                std::vector<SCIP_VAR*> vv = {d.a_var[v]};
                std::vector<double> vl = {-1.0};
                for (size_t ci = 0; ci < copies.size(); ++ci) {
                    int mi = copies[ci];
                    vv.push_back(xt_map[{g, mi, v}]); vl.push_back(1.0);
                    for (auto const& [w, xv] : outgoing[ci][v]) { vv.push_back(xv); vl.push_back(1.0); }
                }
                addEQ(vv, vl, 0.0, "onroute_out_" + std::to_string(g) + "_" + std::to_string(v));
            }
        }
        if (!opt.pooled) {
            // identical machines: order by busy time, load[mi] >= load[mi+1]
            std::vector<std::vector<SCIP_VAR*>> loadvars(M);
            std::vector<std::vector<double>> loadcoef(M);
            for (size_t ci = 0; ci < copies.size(); ++ci) {
                int mi = copies[ci];
                for (int v : ops) {
                    double proc_v = d.unit_proc[v];
                    loadvars[mi].push_back(xs_map[{g, mi, v}]); loadcoef[mi].push_back(proc_v);
                    for (auto const& [u, xv] : incoming[ci][v]) { loadvars[mi].push_back(xv); loadcoef[mi].push_back(proc_v); }
                }
            }
            for (int mi = 0; mi < M - 1; ++mi) {
                std::vector<SCIP_VAR*> vv = loadvars[mi];
                std::vector<double> vl = loadcoef[mi];
                for (size_t t = 0; t < loadvars[mi+1].size(); ++t) { vv.push_back(loadvars[mi+1][t]); vl.push_back(-loadcoef[mi+1][t]); }
                addGE(vv, vl, 0.0, "loadorder_" + std::to_string(g) + "_" + std::to_string(mi));
            }
        }
    }

    // ============================================================= purchases / cash
    std::unordered_map<std::string, double> cost_of;
    for (auto const& s : d.stations) {
        double c_ = 0.0;
        for (auto const& [rn, coef] : inst.stations.at(s).inputs)
            if (inst.raws.count(rn)) c_ += coef * inst.raws.at(rn).cost;
        if (c_ > 0) cost_of[s] = c_;
    }
    std::vector<int> P;   // uidx list of purchase events
    for (auto const& [s, c_] : cost_of)
        for (long long j = 0; j < d.U[s]; ++j) P.push_back(d.uid[s][j]);

    // q (the supply unit this sale is drawn from) is needed per-sale for the y cash-timing
    // constraint below: a WIP sale has no S/Z (it "exists" from t=0), a production-unit sale's
    // completion time Z(q)=S[q]+proc(q) must precede the purchase event e before y may be 1.
    struct SaleRec { double price; SCIP_VAR* var; bool wip; int q_uidx; double q_proc; };
    std::vector<SaleRec> sales;
    for (auto const& [key, m_] : sv) {
        const std::string& i = key.first;
        int qi = key.second;
        const SupplyUnit& q = supply[i][qi];
        double qproc = q.wip ? 0.0 : inst.stations.at(d.unit_station[q.uidx]).proc;
        for (auto const& [dd, v] : m_)
            sales.push_back({inst.products.at(dd).price, v, q.wip, q.uidx, qproc});
    }

    double init_cash = (opt.cash_override >= 0) ? opt.cash_override : inst.init_cash;
    double fixed = opt.has_fixed_override ? opt.fixed_override : weeks_fixed(inst, H);
    d.fixed = fixed;
    d.init_cash_used = init_cash;

    double total_purchase = 0.0;
    for (int u : P) total_purchase += cost_of[d.unit_station[u]];
    double Mc = std::max(0.0, total_purchase - init_cash);

    for (auto const& [g, ops] : ops_of_group) {
        std::set<std::string> sts;
        for (int v : ops) sts.insert(d.unit_station[v]);
        double t1 = 1e300, t2 = -1e300;
        for (auto const& s : sts) { t1 = std::min(t1, d.L[s]); t2 = std::max(t2, H - d.T[s]); }
        std::vector<SCIP_VAR*> vv; std::vector<double> vl;
        for (int v : ops) { vv.push_back(d.a_var[v]); vl.push_back(d.unit_proc[v]); }
        double cap = inst.groups.at(g).machines * std::max(0.0, t2 - t1);
        addLE(vv, vl, cap, "groupcap_" + std::to_string(g));
    }

    bool cash_can_bind = init_cash < total_purchase - 1e-9;
    d.cash_can_bind = cash_can_bind;

    // objective accumulation: revenue (sale price coefficients) - purchases (cost coefficients) - fixed(const)
    // Build objective via SCIPchgVarObj since vars were created with obj=0.
    for (auto const& s : d.stations)
        if (cost_of.count(s))
            for (long long j = 0; j < d.U[s]; ++j)
                SCIP_OK_OR_THROW(SCIPchgVarObj(scip, d.a_var[d.uid[s][j]], -cost_of[s]));
    for (auto const& sr : sales)
        SCIP_OK_OR_THROW(SCIPchgVarObj(scip, sr.var, sr.price));
    // constant -fixed term, exactly matching Python's `m.setObjective(revenue - purchases - fixed, ...)`:
    SCIP_OK_OR_THROW(SCIPaddOrigObjoffset(scip, -fixed));

    if (cash_can_bind) {
        for (int ei : P) {
            std::vector<SCIP_VAR*> terms_vars; std::vector<double> terms_coef;  // revenue - purchase, for the cash_e constraint
            for (size_t si = 0; si < sales.size(); ++si) {
                const SaleRec& sr = sales[si];
                // sale completes strictly after S_e in EVERY schedule -> its indicator is always 0 (dropped)
                if (opt.tight_m && !sr.wip && lbS[sr.q_uidx] + sr.q_proc > ubS[ei] + EPS) continue;
                SCIP_VAR* yv = addVarBin("y_" + std::to_string(si) + "_" + std::to_string(ei));
                { std::vector<SCIP_VAR*> vv = {yv, sr.var}; std::vector<double> vl = {1.0, -1.0}; addLE(vv, vl, 0.0, "ybound"); }
                if (!sr.wip) {
                    double Msale = Mbox(ubS[sr.q_uidx] + sr.q_proc - lbS[ei]);
                    std::vector<SCIP_VAR*> vv = {d.S_var[sr.q_uidx], d.S_var[ei], yv};
                    std::vector<double> vl = {1.0, -1.0, Msale};
                    addLE(vv, vl, Msale - sr.q_proc, "ytime_" + std::to_string(si) + "_" + std::to_string(ei));
                }
                terms_vars.push_back(yv); terms_coef.push_back(sr.price);
            }
            double cost_possible = 0.0;
            for (int pi = 0; pi < (int)P.size(); ++pi) {
                int p = P[pi];
                double Mz = Mbox(DELTA - (lbS[p] - ubS[ei]));
                if (opt.tight_m && Mz <= 0) continue;   // p starts >= DELTA after S_e in EVERY schedule: never counted (dropped)
                SCIP_VAR* zv = addVarBin("z_" + std::to_string(pi) + "_" + std::to_string(ei));
                if (opt.fix_cash && d.unit_station[p] == d.unit_station[ei] && d.unit_j[p] < d.unit_j[ei]) {
                    SCIP_OK_OR_THROW(SCIPchgVarLbGlobal(scip, zv, 1.0));
                } else {
                    // S[p]-S[e] + Mz*z + Mz*(1-a[p]) >= DELTA  <=>  S[p]-S[e]+Mz*z-Mz*a[p] >= DELTA-Mz
                    std::vector<SCIP_VAR*> vv = {d.S_var[p], d.S_var[ei], zv, d.a_var[p]};
                    std::vector<double> vl = {1.0, -1.0, Mz, -Mz};
                    addGE(vv, vl, DELTA - Mz, "zorder");
                }
                terms_vars.push_back(zv); terms_coef.push_back(-cost_of[d.unit_station[p]]);
                cost_possible += cost_of[d.unit_station[p]];
            }
            double Mce = opt.tight_m ? std::max(0.0, cost_possible - init_cash) : Mc;
            std::vector<SCIP_VAR*> vv = terms_vars; std::vector<double> vl = terms_coef;
            vv.push_back(d.a_var[ei]); vl.push_back(-Mce);
            addGE(vv, vl, -Mce - init_cash, "cash_" + std::to_string(ei));
        }
    }
    // final aggregate cash check: init_cash + revenue - purchases - fixed >= 0
    {
        std::vector<SCIP_VAR*> vv; std::vector<double> vl;
        for (auto const& sr : sales) { vv.push_back(sr.var); vl.push_back(sr.price); }
        for (int u : P) { vv.push_back(d.a_var[u]); vl.push_back(-cost_of[d.unit_station[u]]); }
        addGE(vv, vl, fixed - init_cash, "cash_final");
    }

    return {scip, std::move(d)};
}

} // namespace gsim
