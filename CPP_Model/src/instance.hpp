// instance.hpp -- C++ port of engine/gsim_loader.py (Instance, Station, RawMaterial, Product, Group)
// and the parts of engine/glsp_scheduler.py / gsim_models.py the per-unit model needs
// (_station_ceiling, weeks_fixed). Faithful, line-for-line port -- see the Python originals
// for the "why", this file keeps the "what" identical.
#pragma once
#include <string>
#include <vector>
#include <map>
#include <set>
#include <unordered_map>
#include <unordered_set>
#include <cmath>
#include <stdexcept>
#include <fstream>
#include <algorithm>
#include "../third_party/json.hpp"

namespace gsim {

using json = nlohmann::json;

constexpr double MIN_PER_MACHINE_WEEK = 5.0 * 8.0 * 60.0;  // 2400

struct Group {
    int index = 0;
    std::string colour;
    int machines = 0;
    double setup = 0.0;
    double mf = 0.0;
    double mr = 0.0;
    double availability() const { return (mf + mr) > 0 ? mf / (mf + mr) : 1.0; }
};

struct Station {
    std::string id;
    int col = 0, row = 0;
    int group = 0;
    double proc = 0.0;
    double setup = 0.0;
    double wip = 0.0;
    std::map<std::string, int> inputs;   // node id -> units consumed per unit produced (coefficient)
};

struct RawMaterial {
    std::string id;
    int col = 0, row = 0;
    double cost = 0.0;
    double stock = 0.0;
};

struct Product {
    std::string id;
    int col = 0, row = 0;
    double demand = 0.0;
    double price = 0.0;
    std::vector<std::string> sources;
};

struct Instance {
    std::string name;
    int weeks = 1;
    double fixed_expense = 0.0;   // per week
    double init_cash = 0.0;
    std::map<int, Group> groups;
    std::map<std::string, Station> stations;
    std::map<std::string, RawMaterial> raws;
    std::map<std::string, Product> products;
    std::map<std::string, std::map<std::string, int>> consumers;  // node id -> {station id: coeff}
    std::vector<std::string> topo;                                 // station ids, upstream first
    std::vector<std::string> setup_conflicts;                      // station-level setups that disagree with their group (ignored)

    double total_fixed() const { return weeks * fixed_expense; }

    // Stations that can influence some demand node (DFS from every product's sources).
    std::set<std::string> reachable_stations() const {
        std::set<std::string> keep;
        std::vector<std::string> stack;
        for (auto const& [d, p] : products)
            for (auto const& s : p.sources) stack.push_back(s);
        while (!stack.empty()) {
            std::string s = stack.back(); stack.pop_back();
            if (keep.count(s) || !stations.count(s)) continue;
            keep.insert(s);
            for (auto const& [i, coef] : stations.at(s).inputs)
                if (stations.count(i)) stack.push_back(i);
        }
        return keep;
    }
};

// ----------------------------------------------------------------------- helpers
inline double mean_time(const json& cfg) {
    if (cfg.is_null()) return 0.0;
    if (cfg.is_number()) return cfg.get<double>();
    if (cfg.is_boolean()) return 0.0;  // JS `0` sometimes serialises oddly; defensive
    int code = cfg.value("code", 0);
    if (code == 0) return cfg.value("time", 0.0);
    return cfg.value("mean", 0.0);
}

inline std::string node_name(int col, int row) {
    return std::string(1, char('A' + col)) + std::to_string(row);
}

// ----------------------------------------------------------------------- loading
inline Instance load_param(const std::string& path) {
    std::ifstream f(path);
    if (!f.good()) throw std::runtime_error("Scenario file not found: " + path);
    json data;
    f >> data;

    Instance inst;
    const json& meta = data.at("metadata");
    inst.name = meta.value("fileName", std::string("param"));
    inst.weeks = meta.value("weeks", 1);
    inst.fixed_expense = meta.value("fixedExp", 0.0);
    inst.init_cash = meta.value("initCash", 0.0);

    for (auto const& r : data.at("resourceInfo")) {
        Group g;
        g.index = r.at("type").get<int>();
        g.colour = r.value("colour", std::to_string(g.index));
        g.machines = r.at("num").get<int>();
        json cfg = r.value("setupTimeConfig", json::object());
        g.setup = mean_time(cfg);
        g.mf = cfg.value("mf", 0.0);
        g.mr = cfg.value("mr", 0.0);
        inst.groups[g.index] = g;
    }

    const json& grid = data.at("processInfo");
    for (size_t c = 0; c < grid.size(); ++c) {
        const json& col = grid[c];
        for (size_t r = 0; r < col.size(); ++r) {
            const json& n = col[r];
            if (n.value("isDummy", false)) continue;
            std::string nid = node_name((int)c, (int)r);
            std::vector<std::string> kids;
            if (n.contains("childNodes"))
                for (auto const& k : n["childNodes"])
                    kids.push_back(node_name(k[0].get<int>(), k[1].get<int>()));

            if (n.contains("cost")) {
                RawMaterial rm;
                rm.id = nid; rm.col = (int)c; rm.row = (int)r;
                rm.cost = n.at("cost").get<double>();
                rm.stock = n.value("units", 0.0);
                inst.raws[nid] = rm;
            } else if (n.value("isDemand", false)) {
                Product p;
                p.id = nid; p.col = (int)c; p.row = (int)r;
                p.demand = n.value("units", 0.0);
                p.price = n.value("sellingPrice", 0.0);
                p.sources = kids;
                inst.products[nid] = p;
            } else {
                Station st;
                st.id = nid; st.col = (int)c; st.row = (int)r;
                int g = n.at("type").get<int>();
                if (!inst.groups.count(g))
                    throw std::runtime_error(nid + ": machine type " + std::to_string(g) + " missing from resourceInfo");
                st.group = g;
                st.proc = n.contains("procConfig") ? mean_time(n["procConfig"]) : 0.0;
                // Setup is a machine-GROUP property: resourceInfo[g].setupTimeConfig is the single source of truth.
                // A station-level setupConfig is ignored (a disagreement is recorded in inst.setup_conflicts).
                st.setup = inst.groups[g].setup;
                if (n.contains("setupConfig") && n["setupConfig"].is_object()) {
                    double sv = mean_time(n["setupConfig"]);
                    if (std::fabs(sv - st.setup) > 1e-9) inst.setup_conflicts.push_back(nid + ": station setup " + std::to_string(sv) + " ignored, group setup " + std::to_string(st.setup));
                }
                st.wip = n.value("units", 0.0);
                std::map<std::string, int> inputs;
                for (auto const& k : kids) inputs[k]++;
                st.inputs = inputs;
                inst.stations[nid] = st;
            }
        }
    }

    // ---- validate + topo sort (Kahn's algorithm), mirrors _validate_and_index
    std::set<std::string> known;
    for (auto const& [id, _] : inst.stations) known.insert(id);
    for (auto const& [id, _] : inst.raws) known.insert(id);
    for (auto const& [sid, st] : inst.stations)
        for (auto const& [i, _] : st.inputs)
            if (!known.count(i))
                throw std::runtime_error("station " + sid + " lists input " + i + ", which is not a station or raw material");
    for (auto const& [d, p] : inst.products)
        for (auto const& s : p.sources)
            if (!inst.stations.count(s))
                throw std::runtime_error("demand " + d + " is fed by " + s + ", which is not a station");

    std::map<std::string, int> indeg;
    for (auto const& [sid, st] : inst.stations) {
        int k = 0;
        for (auto const& [i, _] : st.inputs) if (inst.stations.count(i)) k++;
        indeg[sid] = k;
    }
    std::map<std::string, std::map<std::string, int>> cons;
    for (auto const& [sid, st] : inst.stations)
        for (auto const& [i, a] : st.inputs)
            cons[i][sid] = a;

    std::vector<std::string> ready;
    for (auto const& [s, k] : indeg) if (k == 0) ready.push_back(s);
    std::sort(ready.begin(), ready.end());
    std::vector<std::string> order;
    while (!ready.empty()) {
        std::string s = ready.front(); ready.erase(ready.begin());
        order.push_back(s);
        if (cons.count(s)) {
            std::vector<std::string> js;
            for (auto const& [j, _] : cons[s]) js.push_back(j);
            std::sort(js.begin(), js.end());
            for (auto const& j : js) {
                indeg[j]--;
                if (indeg[j] == 0) ready.push_back(j);
            }
        }
    }
    if (order.size() != inst.stations.size())
        throw std::runtime_error("routing graph has a cycle; the model needs an acyclic bill of materials");
    inst.topo = order;
    inst.consumers = cons;
    return inst;
}

// ----------------------------------------------------------------------- gsim_models.weeks_fixed
inline double weeks_fixed(const Instance& inst, double horizon_min) {
    int weeks = std::max(1, (int)std::ceil(std::round(horizon_min) / MIN_PER_MACHINE_WEEK - 1e-9));
    return weeks * inst.fixed_expense;
}

// ----------------------------------------------------------------------- glsp_scheduler._station_ceiling
inline std::map<std::string, double> station_ceiling(const Instance& inst) {
    std::map<std::string, double> req;
    for (auto const& [d, p] : inst.products)
        for (auto const& s : p.sources)
            req[s] = req.count(s) ? req[s] + p.demand : p.demand;
    std::map<std::string, double> st_cap;
    for (auto it = inst.topo.rbegin(); it != inst.topo.rend(); ++it) {
        const std::string& sid = *it;
        double r = req.count(sid) ? req[sid] : 0.0;
        double cap = std::max(0.0, r - inst.stations.at(sid).wip);
        st_cap[sid] = cap;
        for (auto const& [inp, a] : inst.stations.at(sid).inputs)
            req[inp] = (req.count(inp) ? req[inp] : 0.0) + a * cap;
    }
    return st_cap;
}

} // namespace gsim
