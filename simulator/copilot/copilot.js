/* copilot.js -- integrates the prescriptive co-pilot into the Process Simulator.
 *
 * What a visitor gets: load any built-in plant and a "Co-Pilot" button lights up. The drawer shows
 * the recommended plan for that plant, computed once when the plant loads:
 *   - PLAN: expected profit with its revenue / raw / fixed breakdown, units, finish time, cash floor,
 *   - RAW: what to buy at the start so the first hour of the plan is executable,
 *   - PLAYBOOK: the full recommended sequence per machine,
 *   - PRODUCTS: demand vs what the plan sells.
 * The plan is static: it is the already-optimised prescription for the untouched starting state and
 * does not re-plan as the game moves. (Live re-planning was built and evaluated, then set aside:
 * the plan treats machine moves as free and instant, while the simulator charges setup time and
 * discards in-progress work on every move, so live advice overstated what a player could reach.)
 *
 * Plant recognition: the loaded plant is fingerprinted (same canonical signature as
 * Copilot/_make_brains.py:plant_signature) and matched to a precomputed brain. Any other plant that
 * loads in the simulator - a custom upload through Load, or a modified layout - gets a brain built
 * on the fly in the browser: same structure, but production targets come from propagating the stated
 * demand backwards through the routings instead of the offline aggregate MILP, so the plan is a
 * heuristic recommendation and is labelled as such.
 *
 * Cash convention: the engine pays raw-material cost at job start, the simulator charges at purchase.
 * Reported purchases therefore describe what to buy in the simulator's own terms.
 */
(function () {
  "use strict";
  if (!window.Copilot || !window.COPILOT_BRAINS_BY_SIG) { console.warn("co-pilot: engine or brains missing"); return; }

  // ---------------------------------------------------------------- signature (mirror of _make_brains.py)
  function meanTime(cfg) {
    if (cfg == null || cfg === 0) return 0;
    if (typeof cfg === "number") return cfg;
    if (cfg.code === 0 || cfg.code == null) return (cfg.time != null ? cfg.time : 0);
    return (cfg.mean != null ? cfg.mean : 0);
  }
  function norm(v) {
    if (v == null) return null;
    if (typeof v === "string" && /^-?\d+$/.test(v)) return parseInt(v, 10);
    if (typeof v === "number" && isFinite(v) && Math.floor(v) === v) return Math.floor(v);
    return v;
  }
  function plantSignature(raw) {
    var sig = [];
    (raw.resourceInfo || []).forEach(function (g) {
      sig.push(["g", norm(g.type), norm(g.num), norm(meanTime(g.setupTimeConfig))]);
    });
    (raw.processInfo || []).forEach(function (col, c) {
      (col || []).forEach(function (nd, r) {
        if (!nd || nd.isDummy) return;
        var ch = (nd.childNodes || []).map(function (x) { return [x[0], x[1]]; })
          .sort(function (a, b) { return (a[0] - b[0]) || (a[1] - b[1]); });
        sig.push([norm(c), norm(r), norm(nd.type), norm(meanTime(nd.procConfig)), norm(meanTime(nd.setupConfig)),
                  norm(nd.units || 0), (nd.cost == null ? null : norm(nd.cost)),
                  (nd.sellingPrice == null ? null : norm(nd.sellingPrice)),
                  (nd.isDemand === true) || (r === col.length - 1), ch]);
      });
    });
    var m = raw.metadata || {};
    sig.push(["m", norm(m.fixedExp), norm(m.initCash), norm(m.weeks)]);
    return JSON.stringify(sig);
  }

  // ------------------------------------------------- on-the-fly brain for any plant that loads
  // Mirrors the brain shape from Copilot/_make_brains.py, derived purely from the loaded JSON:
  //   stations / groups / raws / prices / quotas  - read straight from the layout (identical to the
  //     offline builder);
  //   T (time-to-sell) - shortest downstream processing path; matches the offline values on the
  //     built-in plants;
  //   Q (production targets) - the stated demand propagated backwards through the routings. The
  //     offline builder instead takes Q from the aggregate MILP drum plan, which trims targets that
  //     are not worth producing; the on-the-fly targets are therefore a heuristic.
  function buildBrainFromJSON(raw) {
    var meta = raw.metadata || {};
    var weeks = meta.weeks || 1;
    var stations = {}, raws = {}, groups = {}, demandOf = {};
    (raw.resourceInfo || []).forEach(function (g) {
      groups[String(g.type)] = { machines: g.num, setup: meanTime(g.setupTimeConfig), colour: g.colour };
    });
    var posOf = {};
    (raw.processInfo || []).forEach(function (col, c) {
      (col || []).forEach(function (nd, r) {
        if (!nd || nd.isDummy) return;
        if (r === 0) {                       // raw material node
          if (nd.cost != null) raws[String.fromCharCode(65 + c)] = { cost: nd.cost };
          return;
        }
        if (nd.isDemand || r === col.length - 1) {   // demand node
          var sources = [];
          (nd.childNodes || []).forEach(function (ch) {
            var s = String.fromCharCode(65 + ch[0]) + ch[1];
            if (sources.indexOf(s) < 0) sources.push(s);
          });
          demandOf[String.fromCharCode(65 + c) + r] = { units: Number(nd.units) || 0, price: nd.sellingPrice, sources: sources };
          return;
        }
        var name = String.fromCharCode(65 + c) + r;
        posOf[c + "," + r] = name;
        stations[name] = { group: String(nd.type), proc: meanTime(nd.procConfig), setup: meanTime(nd.setupConfig),
          wip: Number(nd.units) || 0, station_inputs: {}, raw_inputs: {}, _c: c, _r: r };
      });
    });
    // inputs (duplicated child entries mean coefficient > 1)
    (raw.processInfo || []).forEach(function (col, c) {
      (col || []).forEach(function (nd, r) {
        var name = posOf[c + "," + r];
        if (!name) return;
        (nd.childNodes || []).forEach(function (ch) {
          var cname = String.fromCharCode(65 + ch[0]);
          if (ch[1] === 0) { stations[name].raw_inputs[cname] = (stations[name].raw_inputs[cname] || 0) + 1; }
          else { cname += ch[1]; if (stations[cname]) stations[name].station_inputs[cname] = (stations[name].station_inputs[cname] || 0) + 1; }
        });
      });
    });
    // consumers + prices/quotas from demand nodes
    var consumers = {};
    Object.keys(stations).forEach(function (s) {
      Object.keys(stations[s].station_inputs).forEach(function (inp) {
        (consumers[inp] = consumers[inp] || []).push({ s: s, coef: stations[s].station_inputs[inp] });
      });
    });
    var quota = {}, price = {};
    Object.keys(demandOf).forEach(function (d) {
      var dm = demandOf[d];
      dm.sources.forEach(function (s) {
        if (!stations[s]) return;
        quota[s] = (quota[s] || 0) + dm.units;
        if (price[s] == null) price[s] = dm.price;
      });
    });
    // depth from raws (topo order), cycle-safe
    var depth = {};
    for (var pass = 0; pass < 40; pass++) {
      var changed = false;
      Object.keys(stations).forEach(function (s) {
        if (depth[s] != null) return;
        var ins = Object.keys(stations[s].station_inputs), d = 0, ok = true;
        ins.forEach(function (i) { if (depth[i] == null) ok = false; else d = Math.max(d, depth[i] + 1); });
        if (ok) { depth[s] = d; changed = true; }
      });
      if (!changed) break;
    }
    Object.keys(stations).forEach(function (s) { if (depth[s] == null) depth[s] = 99; });
    // T: shortest downstream processing path to a sale (matches unit_bounds on the built-ins)
    var T = {};
    Object.keys(stations).sort(function (a, b) { return depth[b] - depth[a]; }).forEach(function (s) {
      var best = null;
      (consumers[s] || []).forEach(function (cn) {
        var t = stations[cn.s].proc + (T[cn.s] || 0);
        if (best == null || t < best) best = t;
      });
      T[s] = best == null ? 0 : best;
    });
    // Q: demand propagated backwards through the routings (heuristic targets; no MILP trim)
    var Q = {};
    Object.keys(quota).forEach(function (s) { Q[s] = quota[s]; });
    Object.keys(stations).sort(function (a, b) { return depth[b] - depth[a]; }).forEach(function (s) {
      (consumers[s] || []).forEach(function (cn) {
        Q[s] = (Q[s] || 0) + cn.coef * (Q[cn.s] || 0);
      });
    });
    Object.keys(stations).forEach(function (s) {
      var st = stations[s], rc = 0;
      Object.keys(st.raw_inputs).forEach(function (r) { rc += st.raw_inputs[r] * ((raws[r] && raws[r].cost) || 0); });
      st.raw_cost = Math.round(rc * 10000) / 10000;
      st.price = price[s] != null ? price[s] : null;
      st.T = Math.round((T[s] || 0) * 10000) / 10000;
      st.Q = Q[s] || 0;
      st.quota = quota[s] || 0;
      delete st._c; delete st._r;
    });
    var qOrder = Object.keys(stations).sort(function (a, b) { return (depth[a] - depth[b]) || (a < b ? -1 : 1); });
    return {
      meta: { params: meta.fileName || "custom", plant_key: meta.fileName || "custom upload",
        H: weeks * 2400, init_cash: meta.initCash || 0, min_per_day: 480, days_per_week: 5,
        weeks: weeks, cash_relaxed: false, fixed_expense: (meta.fixedExp || 0) * weeks },
      groups: groups, raws: raws, stations: stations,
      signature: plantSignature(raw), q_order: qOrder, _onTheFly: true
    };
  }

  // ---------------------------------------------------------------- state
  var CP = { brain: null, plantKey: null, panelOn: true, plan: null, lastMaster: null };

  function cap(s) { return s.charAt(0).toUpperCase() + s.slice(1); }
  function idToPos(id) { return [id.charCodeAt(0) - 65, parseInt(id.slice(1), 10)]; }
  // Machine colour as the simulator draws it: the simulator colours machine group g by its own
  // palette (resourceColourList[g]), the same palette that colours the plant's nodes. The colour
  // label stored in a scenario file can differ, so the simulator's palette is the reference.
  function groupColour(g) {
    if (typeof resourceColourList !== "undefined" && resourceColourList[+g]) return resourceColourList[+g];
    return CP.brain.groups[g] ? CP.brain.groups[g].colour : String(g);
  }
  function machineName(key) {
    var p = key.split("-");
    return cap(groupColour(p[0])) + "-" + (+p[1] + 1);
  }
  // Compress a move queue: repeated blocks become (A3 → C3 → B3) ×N, single repeats A3×N.
  function compressQueue(q) {
    var out = [], i = 0, n = q.length;
    while (i < n) {
      var best = null;
      for (var p = 1; p <= 8 && i + 2 * p <= n; p++) {
        var r = 1;
        while (i + (r + 1) * p <= n) {
          var ok = true;
          for (var k = 0; k < p; k++) if (q[i + r * p + k] !== q[i + k]) { ok = false; break; }
          if (!ok) break;
          r++;
        }
        if (r >= 2 && (p === 1 || p * r >= 4) && (!best || p * r > best.p * best.r)) best = { p: p, r: r };
      }
      if (best) {
        var blk = q.slice(i, i + best.p).join(" \u2192 ");
        out.push(best.p === 1 ? blk + "\u00d7" + best.r : "(" + blk + ") \u00d7" + best.r);
        i += best.p * best.r;
      } else { out.push(q[i]); i++; }
    }
    return out;
  }
  // Playbook with time: consecutive runs of one station are merged ("C5 ×41 (2h10m)"); the arrow carries the
  // changeover (setup) minutes before the next run. Times use mean processing and setup times.
  function fmtMin(m) {
    m = Math.round(m); if (m < 60) return m + "m";
    var h = Math.floor(m / 60), r = m % 60; return h + "h" + (r ? (r < 10 ? "0" : "") + r + "m" : "");
  }
  function playbookParts(q, S) {
    var els = [], last = null, i = 0;
    while (i < q.length) {
      var s = q[i], n = 0; while (i < q.length && q[i] === s) { n++; i++; }
      var setup = (last !== s) ? (S[s].setup || 0) : 0; last = s;
      els.push({ k: s + "\u00d7" + n + "|" + setup, txt: s + " \u00d7" + n + " (" + fmtMin(n * S[s].proc) + ")", setup: setup });
    }
    function arrow(e) { return e.setup > 0 ? " \u2014" + fmtMin(e.setup) + " setup\u2192 " : " \u2192 "; }
    function render(a) { return a.map(function (e, j) { return (j ? arrow(e) : "") + e.txt; }).join(""); }
    var out = [], p0 = 0, n = els.length;
    while (p0 < n) {
      var best = null;
      for (var p = 1; p <= 6 && p0 + 2 * p <= n; p++) {
        var r = 1;
        while (p0 + (r + 1) * p <= n) {
          var ok = true; for (var k = 0; k < p; k++) if (els[p0 + r * p + k].k !== els[p0 + k].k) { ok = false; break; }
          if (!ok) break; r++;
        }
        if (r >= 2 && (!best || p * r > best.p * best.r)) best = { p: p, r: r };
      }
      if (best) {
        out.push({ setup: els[p0].setup, txt: "(" + render(els.slice(p0, p0 + best.p)) + ") \u00d7" + best.r }); p0 += best.p * best.r;
      } else { out.push(els[p0]); p0++; }
    }
    return { text: render(out), cold: els.length ? els[0].setup : 0 };
  }
  function machineKeys() {
    var keys = [], G = CP.brain.groups;
    Object.keys(G).sort(function (a, b) { return a - b; }).forEach(function (g) {
      for (var i = 0; i < G[g].machines; i++) keys.push(g + "-" + i);
    });
    return keys;
  }
  // Full, ready-to-paste solve command for the loaded plant (used by every "solve again" hint).
  // Values come from the stored solve (meta.solve_settings, else the stored Route 1 / Route 2 records); anything not recorded falls back to the class default and is said so.
  function solveSettings(minutes, ov) {
    var B = CP.brain, M = B.meta || {}, SS = M.solve_settings || null, notes = [];
    var MSx = B.m8_short, EXx = B.exact || ((typeof window !== "undefined" && window.EXACT_SCHEDULES) ? window.EXACT_SCHEDULES[M.plant_key] : null);
    var nUnits = 0; Object.keys(B.stations).forEach(function (k) { if (B.stations[k].price) nUnits += Number(B.stations[k].quota || B.stations[k].Q || 0); });
    var tiny = nUnits > 0 && nUnits <= 16;
    var out = { minutes: Math.round(Number(minutes) || M.H || 180), m8: true, pu: true };
    if (SS) { out.m8 = SS.m8 !== false; out.pu = SS.per_unit !== false; }
    var m8L = SS && SS.m8_limit != null ? SS.m8_limit : (MSx && MSx.cap_s != null ? MSx.cap_s : null);
    var puL = SS && SS.per_unit_limit != null ? SS.per_unit_limit : (EXx && EXx.limit != null ? EXx.limit : null);
    out.m8L = m8L != null ? m8L : (tiny ? 60 : 120); out.puL = puL != null ? puL : (tiny ? 120 : 300);
    if (out.m8 && m8L == null) notes.push("schedule solver limit not recorded, default used");
    if (out.pu && puL == null) notes.push("per-unit limit not recorded, default used");
    if (ov && ov.fresh) notes = [];
    if (ov && ov.m8) out.m8 = true;
    if (ov && ov.pu) { out.pu = true; if (!ov.quiet && puL == null && notes.indexOf("per-unit limit not recorded, default used") < 0) notes.push("per-unit limit: default, this route was not run before"); }
    out.notes = notes; out.recorded = !!SS;
    return out;
  }
  function fullCmd(minutes, ov) {
    var B = CP.brain, nm = CP.uploadName || (B.meta && B.meta.params) || "<the Params file name>";
    var folder = /^Params-(101|310|312|350|360|390)\.json$/i.test(nm) ? "simulator/default/" : (/^Params-390_G50at80\.json$/i.test(nm) ? "data/" : (/^Params-LR\d+_/i.test(nm) ? "Toy_Test_Models/" : ""));
    var st = solveSettings(minutes, ov);
    return "python Copilot/_make_brains.py " + folder + nm + " --minutes " + st.minutes + " --m8-limit " + st.m8L + " --per-unit-limit " + st.puL + (st.m8 ? "" : " --no-m8") + (st.pu ? "" : " --no-per-unit") + " --force";
  }
  function settingsDetail(st) {
    function row(k, v, t) { return "<div style=\"margin:2px 0\"><b>" + k + " " + v + "</b><br>" + t + "</div>"; }
    var h = row("--minutes", st.minutes, "Horizon: plant minutes to plan. A longer horizon makes every model larger and the solves slower; profit and bound are for that horizon only, so do not compare them with another horizon.");
    h += row("--m8-limit", st.m8 ? st.m8L + " s" : "(skipped)", "Seconds the schedule solver may run. Raising it only helps when its status was Time limit; if it was Optimal, more time gives the same plan. Lowering it saves time and may stop it earlier.");
    h += row("--per-unit-limit", st.pu ? st.puL + " s" : "(skipped)", "Seconds the per-unit MILP may run. Raising it can turn \u201cbest found\u201d into a proven optimum or a better plan; lowering it can leave no plan on a larger plant.");
    h += row("--no-m8 / --no-per-unit", st.m8 && st.pu ? "(not used)" : "(used above)", "Add to skip that route and save its time. Remove to run it.");
    h += row("--force", "", "Replace this plant\u2019s existing solution file. Without it the script stops and changes nothing.");
    return "<details style=\"margin-top:4px\"><summary>Settings in detail (edit the numbers in the command)</summary>" + h + "</details>";
  }
  function runBlock(minutes, solved) {
    var B = CP.brain, nm = CP.uploadName || (B.meta && B.meta.params) || "<the Params file name>";
    var folder = /^Params-(101|310|312|350|360|390)\.json$/i.test(nm) ? "simulator/default/" : (/^Params-390_G50at80\.json$/i.test(nm) ? "data/" : (/^Params-LR\d+_/i.test(nm) ? "Toy_Test_Models/" : ""));
    var st = solveSettings(minutes, { pu: true, m8: true, quiet: true, fresh: !solved });
    var base = "python Copilot/_make_brains.py " + folder + nm + " --minutes " + st.minutes;
    var fc = solved ? " --force" : "";
    var c1 = base + " --m8-limit " + st.m8L + " --per-unit-limit " + st.puL + fc;
    var c2 = base + " --per-unit-limit " + st.puL + " --no-m8" + fc;
    var c3 = base + " --m8-limit " + st.m8L + " --no-per-unit" + fc;
    function one(lbl, cmd) { return "<div style=\"margin:4px 0 1px\"><b>" + lbl + "</b></div><code style=\"display:block;white-space:pre-wrap;word-break:break-all;padding:1px 0\">" + cmd + "</code>"; }
    var src = solved ? (st.recorded ? "the settings recorded in this solved file" : "the stored horizon of this plant, and the stored or default limits" + (st.notes.length ? " (" + st.notes.join("; ") + ")" : "")) : "the class-rule defaults for this plant";
    var h = "<b>Run commands for this plant</b> (from the project root; values: " + src + "; edit the numbers):" +
      one("1. Both routes (Route 1 and Route 2)", c1) + one("2. Route 1 only (per-unit MILP)", c2) + one("3. Route 2 only (schedule solver + cash repair)", c3);
    h += "<div style=\"margin-top:4px\">" + (solved ? "Each command replaces this plant\u2019s solution file. A single-route run keeps the other route\u2019s stored result only if it was for the same minutes; otherwise that route shows as not solved. " : "") + "Then reload this page and load the file again. The upper bound is always computed.</div>";
    return "<div class=\"hz\">" + h + "</div>";
  }
  function cmdBlock(minutes, ov) {
    var st = solveSettings(minutes, ov);
    var line = "<b>Same settings as the previous run:</b> " + st.minutes + " min, schedule solver limit " + (st.m8 ? st.m8L + " s" : "skipped") + ", per-unit limit " + (st.pu ? st.puL + " s" : "skipped") + (st.notes.length ? " (" + st.notes.join("; ") + ")" : "") + ".";
    var wk = Number(minutes) >= 2400 ? " This is a full week: expect long solves (add --no-m8 --no-per-unit for the upper bound only)." : "";
    return line + "<br>Run this from the project root, then reload this page and load the file again (the existing solution for this plant is replaced):<br><code style=\"display:block;white-space:pre-wrap;word-break:break-all;padding:2px 0\">" + fullCmd(minutes, ov) + "</code>" + settingsDetail(st) + wk;
  }
  // v35: shortest horizon in which any sellable station can finish (processing chain x 1.5 for setups and waiting, rounded up to 60 min); an estimate
  function minHorizon(B) {
    var memo = {};
    function chain(k, d) { if (memo[k] != null) return memo[k]; if (d > 40) return 0; var st = B.stations[k], m = 0; Object.keys(st.station_inputs || {}).forEach(function (i) { if (B.stations[i]) m = Math.max(m, chain(i, d + 1)); }); memo[k] = (Number(st.proc) || 0) + m; return memo[k]; }
    var best = null; Object.keys(B.stations).forEach(function (k) { if (B.stations[k].price) { var c = chain(k, 0); if (c > 0 && (best == null || c < best)) best = c; } });
    return best == null ? 0 : Math.ceil(best * 1.5 / 60) * 60;
  }
  function classHorizon(B, nm) {
    var nSt = Object.keys(B.stations).length, nUnits = 0; Object.keys(B.stations).forEach(function (k) { if (B.stations[k].price) nUnits += Number(B.stations[k].quota || B.stations[k].Q || 0); });
    var tiny = nUnits > 0 && nUnits <= 16 && Number((B.meta && B.meta.H) || 2400) >= 2400, toy = !tiny && (/^Params-LR\d+_/i.test(nm) || nSt <= 12);
    return tiny ? 960 : (toy ? 180 : 60);
  }
  function suggestion(B, nm) {
    var cls = classHorizon(B, nm), mh = minHorizon(B), m = Math.max(cls, mh);
    return { m: m, why: m > cls ? "Suggested horizon " + m + " min: the class rule gives " + cls + " min, but the quickest sellable chain here needs about " + mh + " min of plant time, and a shorter horizon may give no runnable plan (estimate; on Params-310 a plan exists from 90 min, none at 60)." : "Suggested horizon " + m + " min: the class rule for this size of plant." };
  }
  function solvedMin() { var B = CP.brain, MSx = B.m8_short, EXx = B.exact || ((typeof window !== "undefined" && window.EXACT_SCHEDULES) ? window.EXACT_SCHEDULES[B.meta.plant_key] : null); return (MSx && MSx.H) || (EXx && EXx.H) || (B.meta && B.meta.H) || 180; }
  function rupee(n) { var r = Math.round(n); return (r < 0 ? "\u2212" : "") + "\u20b9" + Math.abs(r).toLocaleString("en-IN"); }


  // LR toy scenarios: MILP-proven optima from Copilot/benchmark.json, proven at the benchmark's
  // short test horizons (an MILP-side parameter; the simulator itself always runs one week).
  var BENCHMARK_REF = {
    "LR1_base": { opt: 880, H: 62 }, "LR2_setup": { opt: 800, H: 60 }, "LR3_cash": { opt: 800, H: 62 },
    "LR4_fanout": { opt: 450, H: 40 }, "LR5_coef": { opt: 990, H: 50 }, "LR6_sell_or_continue": { opt: 595, H: 40 },
    "LR7_rates": { opt: 300, H: 30 }, "LR8_diamond_cash": { opt: 540, H: 45 }, "LR9_edge": { opt: 1170, H: 60 },
    "LR10_wip": { opt: 720, H: 30 }, "LR11_changeover": { opt: 540, H: 45 },
    "LR12_setup_diamond": { opt: 1248, H: 90 }, "LR13_multi_setup_cash": { opt: 1190, H: 78 },
    "LR14_deep_diamond": { opt: 708, H: 80 }
  };

  // ---------------------------------------------------------------- per-plant solution files
  // One file per solved plant: solved/<Params file name>.solution.json, written by Copilot/_make_brains.py.
  // A page opened by double-click (file://) cannot list a folder or fetch() a local file, but it can load a
  // <script src>. So each solution file is JSON wrapped in one call, COPILOT_SOLUTION_LOAD({...}); the page loads the
  // file with the same name as the uploaded Params file. The plant is also matched by the fingerprint stored inside.
  // Deleting a solution file therefore makes the plant show "not solved yet" after a reload, with no other step.
  CP.tried = {}; CP.uploadName = null;
  window.COPILOT_SOLUTION_LOAD = function (b) {
    if (b && b.signature) { window.COPILOT_BRAINS_BY_SIG[b.signature] = b; CP.lastMaster = null; }
  };
  document.addEventListener("change", function (e) {
    if (e.target && e.target.id === "selectFiles" && e.target.files && e.target.files[0]) CP.uploadName = e.target.files[0].name;
  }, true);
  // Built-in plants have no uploaded file: the dropdown choice names the file (Params-310 -> Params-310.json, the project case -> Params-390_G50at80.json).
  document.addEventListener("click", function (e) {
    if (!e.target || e.target.id !== "loadSim") return;
    var ex = document.getElementById("existingSelected"), sel = document.getElementById("existingSim");
    if (ex && ex.checked && sel) { var v = sel.options[sel.selectedIndex].value; CP.uploadName = (v === "391" ? "Params-390_G50at80" : "Params-" + v) + ".json"; }
  }, true);
  function loadScript(url, done) {
    var sc = document.createElement("script");
    sc.src = url;
    sc.onload = function () { sc.remove(); done(); };
    sc.onerror = function () { sc.remove(); done(); };
    document.head.appendChild(sc);
  }
  function loadSolutionFor(sig) {
    if (!CP.uploadName) return;            // built-in plants and plants without a known file name have no solution file
    loadScript("copilot/solved/" + encodeURIComponent(CP.uploadName.replace(/\.json$/i, "") + ".solution.json"), function () {});
  }

  // ---------------------------------------------------------------- plant detection + one-shot plan
  function detectPlant() {
    if (typeof masterJSON === "undefined" || !masterJSON || !masterJSON.processInfo) return;
    if (masterJSON === CP.lastMaster) return;
    CP.lastMaster = masterJSON;
    var sig = plantSignature(masterJSON);
    var brain = window.COPILOT_BRAINS_BY_SIG[sig] || null;
    if (!brain) {
      if (!CP.tried[sig]) { CP.tried[sig] = true; loadSolutionFor(sig); }
      try { brain = buildBrainFromJSON(masterJSON); }
      catch (e) { console.warn("co-pilot: could not build a brain for this plant", e); brain = null; }
    }
    CP.brain = brain;
    CP.plantKey = brain ? brain.meta.plant_key : null;
    CP.plan = null;
    if (brain) {
      var fixed = (brain.meta.fixed_expense != null) ? brain.meta.fixed_expense : 20000;
      CP.plan = window.Copilot.runPortfolio(brain, { fixed: fixed }).best;
    }
    var btn = document.getElementById("copilotToggle");
    if (btn) btn.disabled = false;
    renderPanel();
  }

  // Raw to buy at the start: what the first hour of the plan consumes, minus what is on hand.
  function rawStartAdvice() {
    var S = CP.brain.stations, out = [], need = {};
    var horizon = 60;
    (CP.plan.score.rows || []).forEach(function (r) {
      if (r[2] >= horizon) return;
      var ri = S[r[1]] && S[r[1]].raw_inputs;
      if (!ri) return;
      for (var k in ri) need[k] = (need[k] || 0) + ri[k];
    });
    Object.keys(CP.brain.raws || {}).forEach(function (raw) {
      var pos = idToPos(raw);
      var have = 0;
      if (typeof processGraph !== "undefined" && processGraph[pos[0]] && processGraph[pos[0]][pos[1]]) {
        have = processGraph[pos[0]][pos[1]].units || 0;
      }
      var n = need[raw] || 0;
      if (n > 0 || have > 0) out.push({ raw: raw, have: have, need: n, buy: Math.max(0, n - have) });
    });
    return out;
  }

  // ---------------------------------------------------------------- panel UI
  function el(tag, cls, html) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (html != null) e.innerHTML = html;
    return e;
  }

  function ensureChrome() {
    if (document.getElementById("copilotToggle")) return;
    var btn = el("button", "", "Co-Pilot");
    btn.id = "copilotToggle";
    btn.disabled = true;
    btn.style.marginLeft = "10px";
    btn.onclick = function () {
      CP.panelOn = !CP.panelOn;
      syncPanelVisibility();
    };
    var anchor = document.getElementById("view");
    if (anchor && anchor.parentNode) anchor.parentNode.insertBefore(btn, anchor.nextSibling);
    else document.body.appendChild(btn);

    var css = document.createElement("style");
    css.textContent =
      "#copilotPanel{position:fixed;right:0;top:0;height:100%;width:372px;background:#fbfcfd;border-left:1px solid #d5dbe3;" +
      "box-shadow:-4px 0 14px rgba(0,0,0,.08);z-index:900;overflow-y:auto;font-family:Arial,Helvetica,sans-serif;font-size:13px;color:#17222e}" +
      "#copilotPanel .cpad{padding:14px 16px 40px}" +
      "#copilotPanel h2{font-size:16px;margin:2px 0 2px}" +
      "#copilotPanel .csub{color:#5c6b7a;font-size:12px;line-height:1.4;margin-bottom:10px}" +
      "#copilotPanel .hz{border:1px solid #cdd7e1;background:#f4f8fb;border-radius:7px;padding:7px 10px;margin:0 0 10px;font-size:12.5px;line-height:1.5;color:#1d2b39}" +
      "#copilotPanel .hz b{color:#0b3d5c}" +
      "#copilotPanel h3{font-size:12px;text-transform:uppercase;letter-spacing:.6px;color:#5c6b7a;margin:16px 0 6px;border-top:1px solid #e3e8ee;padding-top:12px}" +
      "#copilotPanel .mrow{display:flex;gap:8px;align-items:baseline;padding:5px 8px;background:#fff;border:1px solid #e3e8ee;border-radius:7px;margin-bottom:5px}" +
      "#copilotPanel .mrow .mn{font-weight:700;white-space:nowrap}" +
      "#copilotPanel .chip{display:inline-block;width:9px;height:9px;border-radius:50%;margin-right:5px}" +
      "#copilotPanel .kpi{display:inline-block;background:#fff;border:1px solid #e3e8ee;border-radius:7px;padding:6px 10px;margin:0 6px 6px 0}" +
      "#copilotPanel .kpi b{display:block;font-size:15px}" +
      "#copilotPanel .warn{background:#fdf3f2;border:1px solid #f0c4be;color:#8c2318;border-radius:7px;padding:7px 10px;margin-top:8px}" +
      "#copilotPanel .ok{background:#f1f8f2;border:1px solid #bcdcc2;color:#1c5c30;border-radius:7px;padding:7px 10px;margin-top:8px}" +
      "#copilotPanel .cashchart{display:flex;align-items:flex-end;gap:3px;margin:6px 0 2px}" +
      "#copilotPanel .cashcol{display:flex;flex-direction:column;align-items:center;justify-content:flex-end}" +
      "#copilotPanel .cashbar{width:14px;background:#4f8f4f;border-radius:2px 2px 0 0}" +
      "#copilotPanel .cashbar.neg{background:#b04a4a}" +
      "#copilotPanel .cashlbl{font-size:9px;color:#888;margin-top:1px}" +
      "#copilotPanel .badge{display:inline-block;background:#eaf4ec;border:1px solid #bcdcc2;color:#1c5c30;border-radius:20px;padding:3px 10px;font-size:11.5px;margin-bottom:6px}" +
      "#copilotPanel table{border-collapse:collapse;width:100%}" +
      "#copilotPanel td,#copilotPanel th{border-bottom:1px solid #e9edf2;padding:3px 6px;text-align:left;font-size:12px}" +
      "#copilotPanel .pb{white-space:normal;color:#3c4a57;font-size:11.5px}" +
      "#copilotPanel .ibtn{display:inline-block;width:16px;height:16px;line-height:14px;text-align:center;border:1px solid #8fa3b5;border-radius:50%;background:#fff;color:#35536b;font:italic 700 11px Georgia,serif;margin-left:8px;padding:0;cursor:pointer;vertical-align:middle;text-transform:none;letter-spacing:0}" +
      "#copilotPanel .ibtn.on{background:#0b3d5c;color:#fff;border-color:#0b3d5c}" +
      "#copilotPanel .inote{background:#f4f8fb;border:1px solid #cdd7e1;border-radius:7px;padding:6px 9px;margin:0 0 8px}" +
      "#copilotPanel .inote .csub{margin-bottom:6px}" +
      "#copilotPanel h4{font-size:12px;color:#3c4a57;margin:10px 0 4px}" +
      "#copilotPanel .pscroll{max-height:240px;overflow:auto;border:1px solid #e3e8ee}" +
      "#copilotPanel .move{color:#a05a00;font-weight:600}";
    document.head.appendChild(css);

    var panel = el("div"); panel.id = "copilotPanel";
    panel.appendChild(el("div", "cpad", ""));
    document.body.appendChild(panel);
  }

  function renderPanel() {
    ensureChrome();
    var root = document.getElementById("copilotPanel").firstChild;
    root.innerHTML = "";
    function sec(title, tag) {
      var h = el(tag || "h3", "", title), b = null, box = el("div", "inote");
      box.style.display = "none"; root.appendChild(h); root.appendChild(box);
      return { add: function (html) {
        if (!b) {
          b = el("button", "ibtn", "i"); b.type = "button"; b.title = "Show or hide the explanation"; b.setAttribute("aria-expanded", "false");
          b.onclick = function () { var o = box.style.display === "none"; box.style.display = o ? "block" : "none"; b.className = o ? "ibtn on" : "ibtn"; b.setAttribute("aria-expanded", o ? "true" : "false"); };
          h.appendChild(b);
        }
        box.appendChild(el("div", "csub", html)); } };
    }
    var btn = document.getElementById("copilotToggle");

    if (!CP.brain) {
      if (typeof masterJSON !== "undefined" && masterJSON && masterJSON.processInfo) {
        root.appendChild(el("h2", "", "Co-Pilot"));
        root.appendChild(el("div", "csub", "No prescription is available for this plant (custom upload or modified layout). The co-pilot ships with the built-in plants."));
      }
      return;
    }
    if (btn) btn.disabled = false;
    var B = CP.brain, S = B.stations, sc = CP.plan.score;
    var top = sec("Co-Pilot · " + B.meta.plant_key.replace(/_/g, " "), "h2");
    if (B._onTheFly) {
      root.appendChild(el("div", "csub", "This plant has not been solved yet."));
      var nm = CP.uploadName || "<the Params file name>";
      var md0 = (masterJSON && masterJSON.metadata) || {};
      var isBuiltin = /^Params-(101|310|312|350|360|390|390_G50at80|LR\d+_.*)\.json$/i.test(nm);
      // scale of the loaded plant: stations that matter and demand units (sum of the production targets at the selling stations)
      var nSt = Object.keys(B.stations).length, nUnits = 0;
      Object.keys(B.stations).forEach(function (k) { if (B.stations[k].price) nUnits += Number(B.stations[k].quota || B.stations[k].Q || 0); });
      var isLR = /^Params-LR\d+_/i.test(nm);
      var tiny = nUnits > 0 && nUnits <= 16;
      var toy = !tiny && (isLR || nSt <= 12);
      var hzMin = md0.copilotHorizonMin ? Number(md0.copilotHorizonMin) : (tiny ? 960 : (toy ? 180 : 60));
      var sg0 = suggestion(B, nm); var hzRaised = !md0.copilotHorizonMin && sg0.m > hzMin; if (hzRaised) hzMin = sg0.m;
      var hzNote = md0.copilotHorizonMin ? "The horizon is the one stored in the file." : (tiny ? "The file stores no horizon: very small plant, 2 working days (960 min)." : (toy ? "The file stores no horizon: toy plant, 3 hours (180 min)." : "The file stores no horizon: big plant, 1 hour (60 min)."));
      if (hzRaised) hzNote = sg0.why; var m8Lim = tiny ? 60 : 120, puLim = tiny ? 120 : 300;
      var folder = /^Params-(101|310|312|350|360|390)\.json$/i.test(nm) ? "simulator/default/" : (/^Params-390_G50at80\.json$/i.test(nm) ? "data/" : (/^Params-LR\d+_/i.test(nm) ? "Toy_Test_Models/" : ""));
      var cmd = "python Copilot/_make_brains.py " + folder + nm + " --minutes " + hzMin + " --m8-limit " + m8Lim + " --per-unit-limit " + puLim;
      var why = "Suggested for this plant: " + nSt + " stations, " + nUnits + " demand units, horizon " + hzMin + " min of plant time. " + hzNote + " " + (tiny
        ? "Rule: 16 demand units or fewer. Measured over 960 min (2 working days, one core): the per-unit MILP and the schedule solver both finished with a proven optimum in 0 to 25 s on LR7, LR11, LR12, LR13, LR14 and D1, so 60 s and 120 s leave room."
        : (toy
        ? "Measured on the LR toys over 180 to 240 min (one core): the schedule solver finished in 3 s or less on LR1, LR3, LR7, LR11 and LR12, and its replayed profit equalled the upper bound there. At a 15 s cap the schedule solver stopped at the time limit on LR2, LR4, LR6, LR8, LR9 and LR10 with replayed profit below the bound (not tried at 120 s). The per-unit MILP is the limiting route: at 180 min it gave no plan within 20 s on LR1, LR2 and LR3; on LR1 it proved optimal at 90 min (40 s) but gave only a feasible plan at 120 min within 45 s. Expect the per-unit MILP to end without a proven result at this horizon on plants with hundreds of demand units; --minutes 60 to 90 gives a proven result there (estimate)."
        : "Measured with 20 s caps: Params-360 over 60 min gives a bound of \u22128,000 (fixed expense only, nothing completes in an hour) and the schedule solver gives no plan; Params-390 over 60 min gives no bound and no schedule-solver plan. Expect a bound only and no profit-making plan at this horizon (estimate for the other big plants). For a plan use a longer horizon, for example --days 1, with long solves: The schedule solver took 2,486 s on Params-390 over a week."));
      var where = folder ? "The file is in " + folder.replace(/\/$/, "") + " of the project." : "The browser gives only the file name, not its folder. The script looks the name up in the project root, 'untested files demo', Toy_Test_Models, data and simulator/default; if your file is somewhere else, put its path in front of the name.";
      root.appendChild(el("div", "hz", "<b>Status:</b> not solved yet. No plan, profit or bound is shown.<br><b>To solve it:</b> run this from the project root, then reload this page. Edit only the numbers:<br><code style=\"display:block;white-space:pre-wrap;word-break:break-all;padding:2px 0\">" + cmd + "</code>"));
      var rb0 = el("div"); rb0.innerHTML = runBlock(hzMin, false); root.appendChild(rb0);
      var us0 = sec("About this command");
      us0.add("No solved file exists for this plant in simulator/copilot/solved/ (looked for " + nm.replace(/\.json$/i, "") + ".solution.json).");
      us0.add(why);
      us0.add(where);
      us0.add("<b>--minutes</b> horizon in minutes of plant time (or <b>--days N</b>: N working days of 480 min). <b>--m8-limit</b> seconds allowed for the schedule solver (slot MILP). <b>--per-unit-limit</b> seconds allowed for the per-unit MILP. <b>--no-m8</b> or <b>--no-per-unit</b> skips that route. <b>--force</b> solves again over an existing file. The short form <code>python Copilot/_make_brains.py " + nm + "</code> also works with the script\'s own default horizon (the plant\'s week for the built-in plants, else 480 min). One horizon is used for the upper bound, The schedule solver and the per-unit MILP; past a time limit the panel says not solved within the limit.");
      us0.add("The browser does not produce its own plan for an unsolved plant.");
      return;
    }
    var sub = "recommended plan · fixed prescription for the starting state";
    if (B._onTheFly) sub = "no solved file for this plant: plan computed by the browser (greedy heuristic)";
    top.add(sub);
    if (B.meta.cash_relaxed) root.appendChild(el("div", "csub", "Deficit plant: even the best plan ends cash-negative."));
    var bnd = (B.meta.bound != null) ? B.meta.bound : null;
    var weekMin = (B.meta.H || 2400), nWeeks = Math.max(1, Math.round(weekMin / 2400));
    var wkTxt = nWeeks + " week" + (nWeeks > 1 ? "s" : "");
    var shortH = weekMin < 2400;
    if (shortH) wkTxt = "short horizon: " + Math.round(weekMin) + " min" + (weekMin >= 480 ? " = " + (Math.round(weekMin / 48) / 10) + " working day" + (weekMin >= 960 ? "s" : "") : "") + ", not the week";
    var MS = B.m8_short || null, puNote = (B.meta && B.meta.per_unit_note) || null;
    var EXd = B.exact ? B.exact : ((typeof window !== "undefined" && window.EXACT_SCHEDULES) ? window.EXACT_SCHEDULES[B.meta.plant_key] : null);
    var M8 = B.m8_repair ? B.m8_repair : ((typeof window !== "undefined" && window.M8_REPAIR) ? window.M8_REPAIR[B.meta.plant_key] : null);
    function tbl(head, rowsHtml) { var t = el("div"); t.innerHTML = "<table><tr>" + head.map(function (h) { return "<th>" + h + "</th>"; }).join("") + "</tr>" + rowsHtml + "</table>"; root.appendChild(t); }
    function playbook(machines, note) {
      if (note) root.appendChild(el("div", "csub", note));
      Object.keys(machines).sort(function (x, y) { var p = x.split("-"), q = y.split("-"); return (p[0] - q[0]) || (p[1] - q[1]); }).forEach(function (key) {
        var row = el("div", "mrow"), runs = machines[key], prev = null;
        row.appendChild(el("span", "mn", '<span class="chip" style="background:' + groupColour(key.split("-")[0]) + '"></span>' + machineName(key)));
        row.appendChild(el("span", "pb", runs.length ? runs.map(function (r) {
          var t = (prev !== r.s && r.setup > 0 ? "[" + r.setup + "m setup] " : "") + r.s + " \u00d7" + r.n + " (" + Math.round(r.start) + "\u2013" + Math.round(r.end) + ")"; prev = r.s; return t;
        }).join(" \u2192 ") : "(idle)"));
        root.appendChild(row);
      });
    }

    // ---- v35 main view: status line + ONE schedule to run + U table. Everything else goes into "Details" ----
    var realRoot = root, D = el("div"), cmdSlot = el("div"), chosen = null;
    (function () {
      function nonEmpty(m) { return !!m && Object.keys(m).some(function (k) { return m[k] && m[k].length; }); }
      function gapTxt(profit, ceil) { return ceil < profit ? "" : (profit > 0 ? ", gap " + (((ceil - profit) / profit) * 100).toFixed(1) + "%" : ", gap " + rupee(ceil - profit)); }
      var hz1 = Math.round(weekMin);
      // v38: lead with the best verified runnable plan across both routes (highest profit; a tie goes to Route 1, which can be proven)
      var cands = [];
      function sbOf(E) { return (E && E.gap != null && E.gap < 1e9 && E.profit > 0) ? E.profit * (1 + E.gap) : null; }
      if (EXd && nonEmpty(EXd.machines)) {
        var ok1 = EXd.status === "optimal", ce = null;
        if (!ok1) { var sb1 = sbOf(EXd); ce = (bnd != null && Math.abs(EXd.H - weekMin) < 1 && (sb1 == null || bnd < sb1)) ? bnd : sb1; }
        cands.push({ machines: EXd.machines, route: "Route 1, per-unit MILP", H: EXd.H, profit: EXd.profit, opt: ok1, ceil: ce, rank: 0 });
      }
      if (M8 && nonEmpty(M8.machines)) {
        var eq1 = bnd != null && Math.abs(M8.profit - bnd) < 1;
        cands.push({ machines: M8.machines, route: "Route 2, schedule solver + repair", H: weekMin, profit: M8.profit, opt: eq1, ceil: bnd, rank: 1 });
      } else if (MS && MS.replay && MS.replay.verifier === "PASS" && nonEmpty(MS.replay.replay_plan)) {
        var sameH = Math.abs(MS.H - weekMin) < 1;
        var eq2 = bnd != null && sameH && Math.abs(MS.replay.profit - bnd) < 0.5;
        var c2 = sameH ? bnd : null, sbx = (EXd && Math.abs(EXd.H - MS.H) < 1) ? sbOf(EXd) : null;
        if (sbx != null && (c2 == null || sbx < c2)) c2 = sbx;   // the per-unit solver's own bound for the same horizon is also valid
        cands.push({ machines: MS.replay.replay_plan, route: "Route 2, schedule solver + repair", H: MS.H, profit: MS.replay.profit, opt: eq2, ceil: c2, rank: 1 });
      }
      cands.forEach(function (c) { c.cmp = (cands[0] && Math.abs(c.H - cands[0].H) < 1) ? c.profit : -1e18; });
      cands.sort(function (a, b) { return (b.cmp - a.cmp) || (a.rank - b.rank); });
      chosen = cands.length ? cands[0] : null;
      if (chosen && !chosen.opt && cands.length > 1 && chosen.rank === 1 && EXd && EXd.status === "optimal" && Math.abs(EXd.H - chosen.H) < 1 && Math.abs(EXd.profit - chosen.profit) < 0.5) chosen.opt = true;
      var st;
      if (!chosen && bnd == null && B.meta.init_cash != null && B.meta.fixed_expense != null) {
        var dn = B.meta.init_cash - B.meta.fixed_expense;
        st = "<b>" + ((EXd || MS) ? "No plan found." : "Not solved yet.") + "</b> In the upper-bound model no plan in this " + hz1 + "-min horizon ends with closing cash of at least 0 (its end-of-horizon cash row). Buying nothing ends at cash " + rupee(dn) + " (opening " + rupee(B.meta.init_cash) + " minus fixed expense " + rupee(B.meta.fixed_expense) + "), so even that does not satisfy the row. Run one of the commands below: the script then computes the bound without that row only, and tries both routes.";
      } else if (!chosen && B.meta.closing_cash_row_relaxed) {
        st = "<b>No plan found</b> for " + hz1 + " min. Upper bound (without the closing-cash row): " + rupee(bnd) + ". Opening cash minus fixed expense is " + rupee(B.meta.init_cash - B.meta.fixed_expense) + ", so every plan in this horizon ends below 0; the routes that were run found no runnable plan within their limits.";
      } else if (!chosen && !EXd && !MS && !M8) st = "<b>Not solved yet.</b> No route has been run for this plant. The commands below solve it.";
      else if (!chosen) st = "<b>No plan found.</b> The routes that were run found no runnable plan within their limits. The commands below run them again.";
      else if (chosen.opt) st = "<b>Proven optimal</b> (" + chosen.route + ", " + Math.round(chosen.H) + " min horizon): profit " + rupee(chosen.profit) + "." + ((bnd != null && Math.abs(chosen.H - weekMin) < 1 && chosen.profit < bnd - 0.5) ? " The upper bound " + rupee(bnd) + " is not attainable here (the proven optimum is lower)." : "");
      else st = "<b>Not proven optimal</b>" + (chosen.ceil != null ? " (best proven ceiling " + rupee(chosen.ceil) + gapTxt(chosen.profit, chosen.ceil) + ")" : " (no proven ceiling for this horizon)") + ". " + chosen.route + ", " + Math.round(chosen.H) + " min horizon: profit " + rupee(chosen.profit) + ", runnable.";
      root.appendChild(el("div", "hz", st));
      if (chosen) {
        var h0 = el("div"); root.appendChild(h0);
        root = h0; playbook(chosen.machines, "Machine playbook to run. Each run: station \u00d7 units (start\u2013end minute). A setup of the stated minutes precedes the first unit after a change of station."); root = realRoot;
      }
      root.appendChild(cmdSlot);
    })();
    root = D;

    // ---- HEADER: the proven ceiling and what is solved ----
    var hz = "<b>Upper bound (" + wkTxt + "):</b> " + (bnd == null ? "not reported (cash floor cannot be met)" : rupee(bnd));
    hz += "<br><b>Route 1, per-unit MILP:</b> " + (EXd ? (EXd.status === "optimal" ? "proven optimal" : "best found, not proven") + ", " + EXd.H + " min" : (puNote ? puNote : "not run for this plant"));
    hz += "<br><b>Route 2, schedule solver + repair:</b> " + (M8 ? "solved and verified" : (MS && MS.replay ? "short plan, " + Math.round(MS.H) + " min: the schedule solver " + (MS.status === "optimal" ? "optimal for its own model" : (MS.status === "timelimit" ? "stopped at its time limit, not proven" : MS.status)) + "; verifier " + MS.replay.verifier : (MS ? "no plan within " + MS.cap_s + " s" : "not solved yet")));
    if (!EXd && !M8 && !(MS && MS.replay)) hz += "<br><b>Machine schedule: not solved yet.</b>";
    if (B.meta.closing_cash_row_relaxed) hz += "<br><b>Upper bound note:</b> with the closing-cash row (closing balance after the fixed expense at least 0) this horizon has no feasible plan, so the bound is computed without that row only. Purchases must still be payable from opening cash plus revenue. Opening cash minus fixed expense is negative, so every plan ends below 0.";
    if (EXd && EXd.H && EXd.H < weekMin - 1) hz += "<br><b>Horizon note:</b> the upper bound above is for " + wkTxt + ", but Route 1 covers only " + Math.round(EXd.H) + " min, so the profit and the bound are not comparable. For a matching bound, run a command below with --minutes " + Math.round(EXd.H) + ".";
    root.appendChild(el("div", "hz", hz));
    var sg = !chosen ? suggestion(CP.brain, CP.uploadName || (CP.brain.meta && CP.brain.meta.params) || "") : null;
    var cmdWrap = el("div"); if (sg) cmdWrap.appendChild(el("div", "hz", "<b>" + sg.why + "</b>"));
    var rb = el("div"); rb.innerHTML = runBlock(sg ? sg.m : solvedMin(), true); cmdWrap.appendChild(rb);
    top.add("Upper bound (aggregate model, SCIP, " + wkTxt + "): " + (bnd == null ? "not reported for this plant (the cash floor cannot be met)" : rupee(bnd) + ". No schedule can earn more."));
    top.add("Route 1 is the per-unit MILP (exact, one job per unit). Route 2 is the schedule solver + cash-safe repair. Names used in the README and in the solver code: the upper-bound model is called M2 and the schedule solver is called M8.");
    if (!EXd && !M8 && !(MS && MS.replay)) top.add("Machine schedule: not solved yet. No machine playbook or timing is shown, because no exact or verified schedule exists for this plant.");

    function purchasesBlock(P, s) {
      s.add("<b>How purchases work in the model.</b> Raw material is bought per unit, at the minute a station starts that unit: no lots, no lead time, paid on purchase. Cost of a unit = its raw coefficient \u00d7 the raw price. A unit can start only if cash covers its purchase at that minute. Revenue is banked when a selling unit finishes; a sale and a purchase in the same minute count the sale first. The model has no opening raw stock. Each row groups the units that start in the same minute at the same station; Cash after = balance after that purchase, including all revenue received up to then. Amounts in \u20b9.");
      if (!P || !P.length) { var pn = el("div", "csub", "Purchases timeline: not stored in this solved file. " + cmdBlock(solvedMin())); root.appendChild(pn); return; }
      var tu = 0, tc = 0;
      var rows = P.map(function (p) { tu += p[2]; tc += p[3]; return "<tr><td>" + Math.round(p[0] * 100) / 100 + "</td><td>" + (p[1] == null ? "" : p[1]) + "</td><td>" + p[2] + "</td><td>" + rupee(p[3]) + "</td><td>" + rupee(p[4]) + "</td></tr>"; }).join("");
      var d = el("details"); d.appendChild(el("summary", "", "Purchases timeline (" + P.length + " rows, " + tu + " units, " + rupee(tc) + ")"));
      var h = el("div", "pscroll"); h.innerHTML = "<table><tr><th>Minute</th><th>Station</th><th>Units</th><th>Cost</th><th>Cash after</th></tr>" + rows + "</table>";
      d.appendChild(h); root.appendChild(d);
    }

    // ---- ROUTE 1: per-unit MILP ----
    var r1 = sec("Route 1 \u00b7 Per-unit MILP (SCIP)");
    if (EXd) {
      var pv = (EXd.status === "optimal");
      var lim = EXd.limit ? "time limit " + EXd.limit + " s; " : "";
      root.appendChild(el("div", "csub", (pv ? "Proven optimal over " + EXd.H + " min" : "Best found over " + EXd.H + " min, not proven") + ": " + rupee(EXd.profit) + "."));
      r1.add((pv ? "Proven optimal over " + EXd.H + " min" : "Best found over " + EXd.H + " min, not proven within the limit") + ": " + rupee(EXd.profit) + ". " + lim + (EXd.solve_s != null ? "solve time " + EXd.solve_s + " s. " : "") +
        "The schedule passed the independent replay check. Times are minutes from the start of this " + EXd.H + "-min window (a short test horizon, not the plant's week).");
      root.appendChild(el("div", "kpis", '<span class="kpi"><b>' + rupee(EXd.profit) + '</b>profit over ' + EXd.H + ' min (₹)</span>' +
        '<span class="kpi"><b>' + rupee(EXd.cash_low) + '</b>lowest cash balance (₹), opening ' + rupee(EXd.opening_cash) + '</span>'));
      if (!pv && EXd.gap != null && EXd.gap < 1e9 && EXd.profit > 0) {
        var sb = EXd.profit * (1 + EXd.gap), cb = (bnd != null && bnd < sb) ? bnd : sb;
        root.appendChild(el("div", "csub", "Best proven ceiling: " + rupee(cb) + " (the solver's own bound at the limit is " + rupee(sb) + ", gap " + (EXd.gap * 100).toFixed(1) + "%). The true optimum lies between " + rupee(EXd.profit) + " and that ceiling; not proven."));
        r1.add("The solver's bound is derived from the stored gap as profit \u00d7 (1 + gap). The upper bound is also valid, so the lower of the two is shown as the ceiling.");
      }
      root.appendChild(el("div", "csub", "Revenue " + rupee(EXd.revenue) + " \u2212 raw " + rupee(EXd.raw) + " \u2212 fixed " + rupee(EXd.fixed) + " = profit " + rupee(EXd.profit) + ". Closing cash " + rupee(EXd.closing_cash) + "."));
      var p1 = sec("Purchases", "h4");
      tbl(["Raw bought", "Units", "Cost", "First purchase"], EXd.buys.map(function (b) { return "<tr><td>" + b.raw + "</td><td>" + b.qty + "</td><td>" + rupee(b.cost) + "</td><td>min " + Math.round(b.first) + "</td></tr>"; }).join(""));
      purchasesBlock(EXd.purchases, p1);
      var pb1 = sec("Machine playbook", "h4");
      pb1.add("Machine playbook (exact solution). Each run: station \u00d7 units (start\u2013end minute). A setup of the stated minutes precedes the first unit after a change of station.");
      playbook(EXd.machines, null);
      tbl(["Product", "Price", "Demand", "Sold in window"], EXd.sold.map(function (p) { return "<tr><td>" + p.product + "</td><td>" + rupee(p.price) + "</td><td>" + p.demand + "</td><td>" + p.sold + "</td></tr>"; }).join(""));
    } else {
      if (puNote) { root.appendChild(el("div", "csub", "Per-unit MILP: no result (see status).")); r1.add("Per-unit MILP: " + puNote + ". The bound and Route 2 below are still valid."); }
      else { root.appendChild(el("div", "csub", "Not run for this plant.")); r1.add("Not run for this plant. The per-unit MILP has one job per unit, so its size follows demand. To run it, use these settings. " + cmdBlock(solvedMin(), { pu: true })); }
    }

    // ---- ROUTE 2: M2 + M8 + cash-safe repair ----
    var r2 = sec("Route 2 \u00b7 schedule solver + cash-safe repair");
    if (!M8 && MS) {
      if (MS.replay) {
        var m8st = MS.status === "optimal" ? "optimal for its own model" : (MS.status === "timelimit" ? "stopped at its time limit (" + MS.seconds + " s of " + MS.cap_s + " s), not proven optimal" : MS.status);
        root.appendChild(el("div", "csub", "<b>Schedule solver: " + m8st + ".</b> Short-horizon plan, " + Math.round(MS.H) + " min only."));
        r2.add("SHORT-HORIZON PLAN over " + Math.round(MS.H) + " min only. Compare it with the upper bound for the same " + Math.round(MS.H) + " min (shown above), never with a week figure. The schedule solver (slot MILP, SCIP, " + MS.seconds + " s of a " + MS.cap_s + " s cap, status " + MS.status + (MS.gap != null && MS.gap > 1e-6 ? ", gap " + (MS.gap * 100).toFixed(1) + "%" : "") + ") chose the machine sequences; the cash-safe replay and the independent verifier then checked them: " + MS.replay.verifier + ". The schedule solver's own value is not a proven bound." + (MS.status !== "optimal" ? " The time cap ended the solve before it was proven optimal, so this is a feasible plan only; it may be far from the bound." : ""));
        root.appendChild(el("div", "kpis", '<span class="kpi"><b>' + (bnd == null ? "n/a" : rupee(bnd)) + '</b>Upper bound (aggregate ceiling, ₹)</span>' +
          '<span class="kpi"><b>' + rupee(MS.m8_profit) + '</b>Schedule solver model value, relaxed flows (₹)</span>' +
          '<span class="kpi"><b>' + (MS.status === "optimal" ? "Optimal" : (MS.status === "timelimit" ? "Time limit" : MS.status)) + '</b>Schedule solver status</span>' +
          '<span class="kpi"><b>' + rupee(MS.replay.profit) + '</b>replayed profit after cash repair (₹)</span>' +
          '<span class="kpi"><b>' + MS.replay.verifier + '</b>verifier \u00b7 lowest cash ' + rupee(MS.replay.lowest_cash) + '</span>'));
        if (bnd != null && MS.m8_profit > bnd + 0.5) {
          root.appendChild(el("div", "csub", "Schedule solver model value is above the upper bound (relaxed flows). The replayed profit is the result."));
          r2.add("The schedule solver model value is above the upper bound because the schedule solver passes material between machines as a continuous flow: a downstream run can start on part of a unit that the upstream run has not finished, and the bound counts whole units. So the schedule solver model value is not a plan and not a bound. The replayed profit is the schedule's result.");
        }
        var p2 = sec("Purchases", "h4"); purchasesBlock(MS.replay.purchases, p2);
        if (MS.replay.solver_plan && MS.replay.replay_plan) {
          var pass = MS.replay.verifier === "PASS";
          var same = Math.abs(MS.replay.profit - MS.m8_profit) < 0.5 && !(MS.replay.fractional_slots > 0);
          root.appendChild(el("div", "csub", "<b>Machine playbook, replayed plan after cash repair" + (pass ? " (runnable, verifier PASS; not proven optimal)" : " (verifier did not pass: not runnable as shown)") + "</b>"));
          var h1 = el("div"); root.appendChild(h1);
          var sv1 = root; root = h1; playbook(MS.replay.replay_plan, "Same machine order as the schedule solver, whole units, cash checked at every start. Each run: station \u00d7 units (start\u2013end minute)."); root = sv1;
          var det2 = el("details"); det2.appendChild(el("summary", "", "Schedule solver's own plan, before repair (reference only" + (same ? "; same profit as the replayed plan)" : ": not guaranteed runnable)")));
          var h2 = el("div"); det2.appendChild(h2); root.appendChild(det2);
          var sv2 = root; root = h2; playbook(MS.replay.solver_plan, same ? "Same profit as the replayed plan, no fractional runs." : "Not guaranteed runnable: cash is checked only in total, whole-unit timing is not enforced, and units can be fractional. Each run: station \u00d7 units (start\u2013end minute)."); root = sv2;
          r2.add("<b>Which Route 2 plan to run.</b> Of the two Route 2 plans, the replayed plan is the one to run; the solver plan is collapsed as a reference. The solver plan is what the schedule solver chose in its own model: material may flow in fractions between machines, and cash is checked only as one total over the horizon, so it is not guaranteed runnable. The replayed plan keeps each machine's order, starts a job only when whole input units exist and cash covers its purchase, and was checked by the independent verifier. It is feasible to run, but it is not proven optimal, and it can earn less than the solver plan.");
          r2.add("<b>Why the replayed profit can be lower than the solver value.</b> The gap can come from flow timing, not only from cash. Example, LR15 at 180 min (measured): the solver plans 1,290; the replay gives 740 with cash never below \u20b96,970 (same 740 with unlimited cash). One B6 unit finishes at minute 183 instead of 156, after the horizon. The B9, A9 and C9 jobs queued behind it on the same machine never start, which loses \u20b9550. The replay keeps the order and only delays starts; it does not re-plan around the block.");
        } else {
          root.appendChild(el("div", "csub", "Machine playbooks of this plan are not stored in this solved file. " + cmdBlock(MS.H)));
        }
      } else {
        root.appendChild(el("div", "csub", "The schedule solver found no plan within the " + MS.cap_s + " s limit (" + MS.status + "). No schedule or profit shown."));
        r2.add("The schedule solver found no plan within the " + MS.cap_s + " s limit (" + MS.status + "), so no schedule and no achieved profit are shown. The upper bound and the utilisation table below still apply.");
      }
    } else if (M8) {
      var eq = Math.abs(Math.round(M8.profit) - Math.round(bnd)) < 1;
      root.appendChild(el("div", "csub", eq ? "Profit equals the upper bound: optimal under the stated model conventions. Replay check passed." : "Replay check passed."));
      r2.add("The upper-bound model gives the upper bound " + rupee(bnd) + ". The schedule solver (slot MILP, SCIP, " + Math.floor(M8.m8_seconds).toLocaleString("en-IN") + " s, status " + M8.m8_status + ") chose every machine's sequence. The cash-safe repair kept those sequences and only delayed starts so that cash never goes negative. An independent replay (verify_schedule.py) passed. This stored result was produced under the stricter setup rule (setup starts with the job); schedules valid under it stay valid when setup may overlap the wait. The schedule solver's current mode (setup may overlap the wait, continuous flows) has not been run for this plant.");
      root.appendChild(el("div", "kpis", '<span class="kpi"><b>' + rupee(M8.profit) + '</b>profit over ' + wkTxt + ' (₹)</span>' +
        '<span class="kpi"><b>' + rupee(M8.cash_low) + '</b>lowest cash balance (₹)</span>' +
        '<span class="kpi"><b>Minute ' + Math.round(M8.finish).toLocaleString("en-IN") + '</b>last unit finishes, of ' + weekMin.toLocaleString("en-IN") + ' min</span>'));
      root.appendChild(el("div", "csub", "Revenue " + rupee(M8.revenue) + " \u2212 raw " + rupee(M8.raw) + " \u2212 fixed " + rupee(M8.fixed) + " = profit " + rupee(M8.profit) + "."));
      r2.add((eq ? "The profit equals the upper bound, so it is optimal under the stated model conventions. " : "") + "The machine order is the schedule solver's sequence (repaired for cash); the order itself is not proven optimal, the profit is proven by the bound.");
      tbl(["Product", "Price", "Demand", "Sold"], M8.sold.map(function (p) { return "<tr><td>" + p.product + "</td><td>" + rupee(p.price) + "</td><td>" + p.demand + "</td><td>" + p.sold + "</td></tr>"; }).join(""));
      var p3 = sec("Purchases", "h4"); purchasesBlock(M8.purchases, p3);
      var det = el("details"); det.appendChild(el("summary", "", "Machine playbook of the repaired schedule (" + Object.keys(M8.machines).reduce(function (n, k) { return n + M8.machines[k].length; }, 0) + " runs)"));
      var holder = el("div"); det.appendChild(holder); root.appendChild(det);
      var saveRoot = root; root = holder; playbook(M8.machines, "Each run: station \u00d7 units (start\u2013end minute). Full list: Final_Model/repaired_schedule_390_runs.csv."); root = saveRoot;
    } else {
      root.appendChild(el("div", "csub", "Not solved yet for this plant."));
      r2.add("The upper-bound model (below) is available; the schedule solver and the cash-safe repair have not been run. The schedule solver took 2,486 s (about 41 min) on Params-390, then the repair takes about a second. Until it is run, the panel shows no schedule and no achieved profit for this route. Steps: README, section \u201cRoute 2\u201d.");
    }

    // ---- Utilisation hint (display only; reads the plant data, changes no plan) ----
    (function () {
      var sD = root; root = realRoot;
      var G = B.groups || {}, names = Object.keys(S);
      function load(useWip) {
        var memo = {};
        function prod(x) {
          if (memo[x] != null) return memo[x];
          var need = S[x].quota || 0;
          names.forEach(function (c) { var a = S[c].station_inputs && S[c].station_inputs[x]; if (a) need += a * prod(c); });
          return (memo[x] = Math.max(0, need - (useWip ? (S[x].wip || 0) : 0)));
        }
        var perG = {}, perS = {};
        names.forEach(function (x) { var m = prod(x) * S[x].proc; perS[x] = { units: prod(x), min: m }; perG[S[x].group] = (perG[S[x].group] || 0) + m; });
        return { g: perG, s: perS };
      }
      var L0 = load(false), L1 = load(true), LM = {};
      names.forEach(function (x) { LM[S[x].group] = (LM[S[x].group] || 0) + (S[x].Q || 0) * S[x].proc; });
      var gk = Object.keys(G).filter(function (g) { return L0.g[g] > 0; }).sort(function (a, b) { return a - b; });
      if (!gk.length) { root = sD; return; }
      function pct(v) { return (100 * v).toFixed(1) + "%"; }
      var us = sec("Utilisation hint (U) \u00b7 " + wkTxt);
      var rows = gk.map(function (g) {
        var capm = G[g].machines * weekMin, u0 = L0.g[g] / capm, u1 = L1.g[g] / capm;
        return "<tr><td>" + groupColour(g) + " (" + G[g].machines + "\u00d7" + Math.round(weekMin) + ")</td><td>" + Math.round(capm) + "</td><td>" + Math.round(L0.g[g]) + "</td><td>" + pct(u0) +
          "</td><td>" + Math.round(L1.g[g]) + "</td><td><b>" + pct(u1) + "</b></td><td>" + Math.round(LM[g] || 0) + "</td><td>" + pct((LM[g] || 0) / capm) + "</td></tr>"; }).join("");
      tbl(["Group (machines \u00d7 min)", "Avail. min", "Load, no WIP", "U", "Load, WIP credited", "U, WIP credited", "Bound-plan load", "U, bound plan"], rows);
      var tw = root.lastChild; tw.style.cssText = "font-size:9px;overflow-x:auto"; Array.prototype.forEach.call(tw.querySelectorAll("th,td"), function (c) { c.style.padding = "2px 2px"; });
      var det = el("details"); det.appendChild(el("summary", "", "Load per station (WIP credited)"));
      var srows = names.filter(function (x) { return L1.s[x].min > 0; }).sort().map(function (x) {
        return "<tr><td>" + x + "</td><td>" + groupColour(S[x].group) + "</td><td>" + Math.round(L1.s[x].units) + "</td><td>" + S[x].proc + "</td><td>" + Math.round(L1.s[x].min) + "</td></tr>"; }).join("");
      var t2 = el("div"); t2.innerHTML = "<table><tr><th>Station</th><th>Group</th><th>Units to make</th><th>Min per unit</th><th>Load (min)</th></tr>" + srows + "</table>";
      det.appendChild(t2); root.appendChild(det);
      us.add((shortH ? "Horizon here is " + Math.round(weekMin) + " min, not the week, so the load covers only the units sold within it, and a value above 100% means those units do not fit. " : "") + "U = processing minutes needed \u00f7 (machines \u00d7 minutes per machine-week \u00d7 weeks). The units counted are the units the stored upper-bound plan sells in this horizon, traced back through the routing (the stated demand when no solved file is loaded). Opening WIP is credited at the station it sits in and upstream of it. Setups, breakdowns and waiting are not included, so U below 100% is necessary for those units to fit, not sufficient. The last two columns use the units the stored upper-bound plan makes at each station (run minutes only). All columns are read-outs of stored or plant data; they do not change any plan or bound.");
      root.appendChild(el("div", "csub", "U = minutes needed \u00f7 minutes available. Below 100% is necessary, not sufficient."));
      root = sD;
    })();

    // ---- M2 aggregate solution ----
    var m2 = sec("Upper-bound plan (aggregate) \u00b7 " + wkTxt);
    var qrows = Object.keys(S).filter(function (s) { return S[s].Q > 0 || S[s].quota > 0; }).map(function (s) {
      return "<tr><td>" + s + "</td><td>" + S[s].Q + "</td></tr>"; }).join("");
    tbl(["Station", "Units to make"], qrows);
    m2.add("Quantities from the aggregate (drum) model; its objective is the upper bound above. These are quantities, not a timed schedule. The browser does not build a schedule of its own.");
    m2.add("The sell quota (units sold from a selling station) is not shown as a column. In every plant stored here it equals Units to make at the selling stations, and the stations upstream follow from it. The two can differ only if a station has opening WIP, or a station both sells and feeds a downstream station. The utilisation table still uses the quota.");
    var dd = el("details"); dd.appendChild(el("summary", "", "Details (both routes, purchases, upper-bound plan" + (chosen ? ", run commands" : "") + ")"));
    if (chosen) D.insertBefore(cmdWrap, D.firstChild); else cmdSlot.appendChild(cmdWrap);
    dd.appendChild(D); realRoot.appendChild(dd); root = realRoot;
  }

  // never cover the simulator's modals (load dialog, purchase dialog, week-end financials)
  function modalOpen() {
    var ms = document.querySelectorAll(".modal");
    for (var i = 0; i < ms.length; i++) if (ms[i].style.display === "block") return true;
    return false;
  }
  function syncPanelVisibility() {
    var p = document.getElementById("copilotPanel");
    var on = CP.panelOn && !modalOpen();
    if (p) p.style.display = on ? "block" : "none";
    // keep the plant canvas clear of the drawer: shrink the canvas container's visible
    // width by the drawer width while the drawer is open (horizontal scroll still works).
    var c = document.getElementById("container");
    if (c) c.style.marginRight = (on && p) ? (p.offsetWidth + "px") : "";
  }

  // ---------------------------------------------------------------- boot
  function boot() {
    ensureChrome();
    var mo = new MutationObserver(function () { syncPanelVisibility(); });
    document.querySelectorAll(".modal").forEach(function (m) {
      mo.observe(m, { attributes: true, attributeFilter: ["style"] });
    });
    setInterval(function () { detectPlant(); syncPanelVisibility(); }, 800);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot);
  else boot();

  // test/debug handle (no UI effect)
  window.COPILOT_DEBUG = { CP: CP, plantSignature: plantSignature, detectPlant: detectPlant };
})();
