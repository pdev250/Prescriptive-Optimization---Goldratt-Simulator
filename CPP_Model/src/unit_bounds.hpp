// unit_bounds.hpp -- C++ port of unit_model.py's unit_bounds(). Line-for-line faithful:
// same three quantities (L, T, U), same three-pass tightening, same floor/int semantics.
#pragma once
#include "instance.hpp"
#include <vector>
#include <unordered_map>
#include <algorithm>
#include <cmath>

namespace gsim {

struct Bounds {
    std::vector<std::string> stations;              // topo order, filtered to reachable
    std::unordered_map<std::string, long long> U;
    std::unordered_map<std::string, double> L, T;
};

inline Bounds unit_bounds(const Instance& inst, double H) {
    std::set<std::string> keep = inst.reachable_stations();
    std::vector<std::string> stations;
    for (auto const& s : inst.topo) if (keep.count(s)) stations.push_back(s);

    auto ceil_s = station_ceiling(inst);

    std::set<std::string> sources;
    for (auto const& [d, p] : inst.products)
        for (auto const& s : p.sources) sources.insert(s);

    std::unordered_map<std::string, double> L, T;

    // L: upstream first (stations is already upstream-first)
    for (auto const& s : stations) {
        const Station& st = inst.stations.at(s);
        double best = 0.0;
        for (auto const& [i, coef] : st.inputs) {
            if (inst.stations.count(i)) {
                double term = (inst.stations.at(i).wip >= coef) ? 0.0 : (L.at(i) + inst.stations.at(i).proc);
                best = std::max(best, term);
            }
        }
        L[s] = best;
    }

    // T: downstream first (reverse of stations)
    for (auto it = stations.rbegin(); it != stations.rend(); ++it) {
        const std::string& s = *it;
        if (sources.count(s)) {
            T[s] = 0.0;
        } else {
            double best = 1e300;
            bool any = false;
            if (inst.consumers.count(s)) {
                for (auto const& [c, coef] : inst.consumers.at(s)) {
                    if (!keep.count(c)) continue;
                    any = true;
                    best = std::min(best, inst.stations.at(c).proc + T.at(c));
                }
            }
            T[s] = any ? best : 0.0;   // defensive: Python would raise on empty; shouldn't happen on valid instances
        }
    }

    std::unordered_map<std::string, long long> U;
    for (auto const& s : stations) {
        const Station& st = inst.stations.at(s);
        int mach = inst.groups.at(st.group).machines;
        double window = H - L[s] - T[s];
        long long cb = (long long)mach * std::max(0LL, (long long)std::floor(window / st.proc + 1e-9));
        long long cap = (long long)std::floor(ceil_s.at(s) + 1e-9);
        U[s] = std::min(cb, cap);
    }

    for (int pass = 0; pass < 3; ++pass) {
        // cannot out-produce the inputs
        for (auto const& s : stations) {
            for (auto const& [i, coef] : inst.stations.at(s).inputs) {
                if (inst.stations.count(i) && keep.count(i)) {
                    long long bound = (long long)std::floor((double)(U[i] + inst.stations.at(i).wip) / coef + 1e-9);
                    U[s] = std::min(U[s], bound);
                }
            }
        }
        // cannot out-produce what is absorbed
        for (auto it = stations.rbegin(); it != stations.rend(); ++it) {
            const std::string& s = *it;
            long long cons = 0;
            if (inst.consumers.count(s))
                for (auto const& [c, coef] : inst.consumers.at(s))
                    if (keep.count(c)) cons += (long long)coef * U[c];
            double dem = 0.0;
            for (auto const& [d, p] : inst.products)
                for (auto const& src : p.sources)
                    if (src == s) { dem += p.demand; break; }
            U[s] = std::min(U[s], cons + (long long)dem);
        }
    }

    Bounds b;
    b.stations = stations;
    b.U = U; b.L = L; b.T = T;
    return b;
}

} // namespace gsim
