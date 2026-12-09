/* engine.js (the single Co-Pilot engine, used by simulator.html and Copilot/index.html) -- faithful JS port of Final_Model/providers.py:seq_greedy + executor.py:execute.
 * Pure functions, no DOM. Works in Node (module.exports) and the browser (window.Copilot).
 *
 * The whole point: seqGreedy can be SEEDED with an arbitrary current state (live game), not just the
 * opening state, so the same dispatcher that reproduces the verified plan also answers
 * "what should each machine do next from here?" -- the live recommendation.
 */
(function (root) {
  "use strict";

  // ---- minimal binary min-heap keyed by [fin, seq] (seq unique => total order, matches Python heapq) ----
  function Heap() { this.a = []; }
  Heap.prototype.push = function (x) {
    const a = this.a; a.push(x); let i = a.length - 1;
    while (i > 0) { const p = (i - 1) >> 1; if (less(a[i], a[p])) { swap(a, i, p); i = p; } else break; }
  };
  Heap.prototype.pop = function () {
    const a = this.a, top = a[0], last = a.pop();
    if (a.length) { a[0] = last; let i = 0; const n = a.length;
      for (;;) { let l = 2 * i + 1, r = l + 1, m = i;
        if (l < n && less(a[l], a[m])) m = l;
        if (r < n && less(a[r], a[m])) m = r;
        if (m === i) break; swap(a, i, m); i = m; } }
    return top;
  };
  Heap.prototype.size = function () { return this.a.length; };
  function less(x, y) { return x[0] < y[0] || (x[0] === y[0] && x[1] < y[1]); }
  function swap(a, i, j) { const t = a[i]; a[i] = a[j]; a[j] = t; }

  // lexicographic compare of equal-length numeric arrays: <0, 0, >0
  function cmp(x, y) { for (let i = 0; i < x.length; i++) { if (x[i] < y[i]) return -1; if (x[i] > y[i]) return 1; } return 0; }

  const EPS = 1e-9;

  /* Build the machine list and per-group station lists in the SAME order Python does:
   * remaining is iterated in station-insertion order; by_group groups appear first-seen; machines
   * are [(g,0..machines-1)] in by_group key order. Tie-breaking in pick() depends on this order. */
  function scaffold(brain) {
    const S = brain.stations, G = brain.groups;
    // Dispatch order must match the Python drum variable order (brain.q_order), because pick()'s
    // ties and the machine iteration order both depend on it. Fall back to station order if absent.
    const stationIds = brain.q_order ? brain.q_order.slice() : Object.keys(S);
    const byGroup = {}, groupOrder = [];
    for (const s of stationIds) {
      if (S[s].Q > 0) {
        const g = String(S[s].group);
        if (!byGroup[g]) { byGroup[g] = []; groupOrder.push(g); }
        byGroup[g].push(s);
      }
    }
    const machines = [];
    for (const g of groupOrder) {
      const n = G[g].machines;
      for (let i = 0; i < n; i++) machines.push({ g: g, i: i, key: g + "-" + i });
    }
    return { S, G, stationIds, byGroup, groupOrder, machines };
  }

  function drumGroup(brain, sc, remaining) {
    let best = null, bestG = null;
    for (const g of sc.groupOrder) {
      let load = 0;
      for (const s of sc.byGroup[g]) load += sc.S[s].proc * (remaining[s] || 0);
      load /= sc.G[g].machines;
      if (best === null || load > best) { best = load; bestG = g; }
    }
    return bestG;
  }

  /* seqGreedy: construct per-machine job queues by cash-pulled dispatch.
   * opts.seed (optional) overrides the opening state for live re-planning:
   *   { avail:{s:units}, remaining:{s:units}, cash:Number, t:Number,
   *     machLast:{key:station}, machFree:{key:minute} }
   * Returns { queues:{key:[station,...]}, machines, nextJob:{key:station|null} } where nextJob is
   * the FIRST pick each machine makes at the seed time -- i.e. the live recommendation. */
  function seqGreedy(brain, rule, opts) {
    opts = opts || {};
    const sc = scaffold(brain), S = sc.S;
    const H = brain.meta.H;
    const seed = opts.seed || null;

    const remaining = {};
    for (const s of sc.stationIds) if (S[s].Q > 0) remaining[s] = S[s].Q;
    if (seed && seed.remaining) for (const s in seed.remaining) remaining[s] = seed.remaining[s];

    const Q0 = {};
    for (const s of sc.stationIds) if (S[s].Q > 0) Q0[s] = Math.max(1, S[s].Q);

    const avail = {};
    for (const s of sc.stationIds) avail[s] = S[s].wip;
    if (seed && seed.avail) for (const s in seed.avail) avail[s] = seed.avail[s];

    const need = {};
    for (const s of sc.stationIds) need[s] = S[s].station_inputs || {};
    const costOf = {}, priceOf = {}, quota = {};
    for (const s of sc.stationIds) { costOf[s] = S[s].raw_cost || 0; priceOf[s] = S[s].price; quota[s] = S[s].quota || 0; }

    let cash = (seed && seed.cash != null) ? seed.cash : brain.meta.init_cash;
    const machFree = {}, machLast = {}, queues = {};
    for (const m of sc.machines) { machFree[m.key] = (seed && seed.machFree && seed.machFree[m.key]) || 0; machLast[m.key] = (seed && seed.machLast && seed.machLast[m.key]) || null; queues[m.key] = []; }

    const downed = {};
    if (opts.downed) for (const k of opts.downed) downed[k] = true;

    const dg = drumGroup(brain, sc, remaining);
    const sold = (seed && seed.sold) ? Object.assign({}, seed.sold) : {};
    const evts = new Heap();
    let seq = 0;
    // re-create pending completions of in-progress jobs so busy machines actually free up
    if (seed && seed.pendingEvents) for (const pe of seed.pendingEvents) { seq += 1; evts.push([pe[0], seq, pe[1]]); }
    let t = (seed && seed.t != null) ? seed.t : 0;
    const nextJob = {};   // first station each machine starts from the seed state = its live "do this next"

    function pick(m) {
      const g = m.g; let best = null, bestS = null;
      for (const s of sc.byGroup[g]) {
        if ((remaining[s] || 0) <= 0) continue;
        let ok = true;
        for (const i in need[s]) if (avail[i] < need[s][i]) { ok = false; break; }
        if (!ok) continue;
        const c = costOf[s]; if (cash < c - EPS) continue;
        const setup = (machLast[m.key] !== s) ? S[s].setup : 0;
        if (t + setup + S[s].proc > H + EPS) continue;    // tail_aware=false in the pipeline
        const frac = (Q0[s] - remaining[s]) / Q0[s];
        let key;
        if (rule === "balance") key = [Math.floor(frac * 10), S[s].T, setup === 0 ? 0 : 1];
        else if (rule === "drum") { const band = (g === dg) ? 2 : 10; key = [Math.floor(frac * band), setup === 0 ? 0 : 1, S[s].T]; }
        else key = [setup === 0 ? 0 : 1, S[s].T, -remaining[s]];   // 'finish'
        if (best === null || cmp(key, best) < 0) { best = key; bestS = s; }
      }
      return bestS;
    }

    function tryStarts() {
      let prog = true;
      while (prog) {
        prog = false;
        for (const m of sc.machines) {
          if (downed[m.key]) { if (nextJob[m.key] === undefined) nextJob[m.key] = null; continue; }
          if (machFree[m.key] > t) continue;
          const s = pick(m);
          if (s === null) continue;
          if (nextJob[m.key] === undefined) nextJob[m.key] = s;   // this machine's next job from the seed state
          for (const i in need[s]) avail[i] -= need[s][i];
          cash -= costOf[s];
          const setup = (machLast[m.key] !== s) ? S[s].setup : 0;
          const fin = t + setup + S[s].proc;
          machLast[m.key] = s; machFree[m.key] = fin; remaining[s] -= 1;
          queues[m.key].push(s); seq += 1;
          evts.push([fin, seq, s]);
          prog = true;
        }
      }
    }

    tryStarts();
    while (evts.size()) {
      const e = evts.pop(); t = e[0]; const s = e[2];
      if (priceOf[s] != null && (sold[s] || 0) < quota[s]) { cash += priceOf[s]; sold[s] = (sold[s] || 0) + 1; }
      else avail[s] += 1;
      tryStarts();
    }
    return { queues: queues, machines: sc.machines, nextJob: nextJob };
  }

  /* remainingFixed: fixed expense still owed after minute t0. The simulator charges one week's
   * fixedExp at each week boundary; weeks already ended are sunk. */
  function remainingFixed(brain, t0) {
    const meta = brain.meta;
    const weekMin = (meta.min_per_day || 480) * (meta.days_per_week || 5);
    const weeksTotal = meta.weeks || Math.max(1, Math.ceil(meta.H / weekMin - 1e-9));
    const perWeek = (meta.fixed_expense != null) ? meta.fixed_expense / weeksTotal : 20000;
    const weeksCharged = Math.floor((t0 + 1e-9) / weekMin);
    return perWeek * Math.max(0, weeksTotal - weeksCharged);
  }

  /* execute: replay fixed per-machine queues on a cash-pulled clock; authoritative profit/metrics.
   * Mirrors executor.py:execute. fixed defaults to the plant's own remaining fixed expense.
   * opts.seed (optional) starts the replay from a live game state: avail/cash/sold/machFree/machLast
   * and pendingEvents (in-progress completions) initialise the replay; clock starts at seed.t and all
   * reported times are absolute. Without a seed this is exactly the pipeline's t=0 executor. */
  function execute(brain, queues, opts) {
    opts = opts || {};
    const S = brain.stations;
    const H = brain.meta.H;
    const seed = opts.seed || null;
    const t0 = (seed && seed.t != null) ? seed.t : 0;
    const fixed = (opts.fixed != null) ? opts.fixed : remainingFixed(brain, t0);
    const need = {}, costOf = {}, priceOf = {}, quota = {};
    for (const s in S) { need[s] = S[s].station_inputs || {}; costOf[s] = S[s].raw_cost || 0; priceOf[s] = S[s].price; quota[s] = S[s].quota || 0; }
    const avail = {}; for (const s in S) avail[s] = (seed && seed.avail && seed.avail[s] != null) ? seed.avail[s] : S[s].wip;
    const sold = {}; for (const s in S) if (priceOf[s] != null) sold[s] = (seed && seed.sold && seed.sold[s]) || 0;

    let cash = (seed && seed.cash != null) ? seed.cash : brain.meta.init_cash, low = cash, lowT = t0;
    const machFree = {}, machLast = {}, ptr = {};
    for (const m in queues) {
      machFree[m] = (seed && seed.machFree && seed.machFree[m]) || 0;
      machLast[m] = (seed && seed.machLast && seed.machLast[m]) || null;
      ptr[m] = 0;
    }
    const evts = new Heap(); let seq = 0, t = t0, revenue = 0, purchases = 0, makespan = t0, lastSale = 0;
    if (seed && seed.pendingEvents) for (const pe of seed.pendingEvents) { seq += 1; evts.push([pe[0], seq, pe[1]]); }
    const rows = [];

    function tryStarts() {
      let prog = true;
      while (prog) {
        prog = false;
        for (const m in queues) {
          const q = queues[m], k = ptr[m];
          if (k >= q.length || machFree[m] > t) continue;
          const st = q[k];
          let ok = true; for (const i in need[st]) if (avail[i] < need[st][i]) { ok = false; break; }
          if (!ok) continue;
          const c = costOf[st]; if (cash < c - EPS) continue;
          for (const i in need[st]) avail[i] -= need[st][i];
          cash -= c; purchases += c; if (cash < low) { low = cash; lowT = t; }
          const setup = (machLast[m] !== st) ? S[st].setup : 0;
          const fin = t + setup + S[st].proc;
          rows.push([m, st, t, setup, fin]);
          machLast[m] = st; machFree[m] = fin; makespan = Math.max(makespan, fin);
          ptr[m] += 1; seq += 1; evts.push([fin, seq, st]); prog = true;
        }
      }
    }

    tryStarts();
    // Day-start cash trace for the panel's cash-over-time view. Fixed expense is charged per
    // started week (2400 min), as in the simulator's end-of-week dialog; the trace deducts each
    // week's charge at its boundary. Operating cash between boundaries ignores fixed, matching the
    // purchase gating above.
    const wks = Math.max(1, Math.round(H / 2400)), perWeek = fixed / wks;
    const trace = [{ day: 0, cash: cash }];
    let nextB = 480;
    function sampleTo(tNow) {
      while (nextB <= tNow + EPS && nextB <= H + EPS) {
        trace.push({ day: Math.round(nextB / 480), cash: cash - perWeek * Math.floor(nextB / 2400) });
        nextB += 480;
      }
    }
    let completed = 0, wasted = 0;
    while (evts.size()) {
      const e = evts.pop(); t = e[0]; const st = e[2];
      sampleTo(t);
      if (t > H + EPS) { wasted += 1; continue; }
      completed += 1;
      const p = priceOf[st];
      const canSell = p != null && (sold[st] < quota[st]);
      if (canSell) { cash += p; revenue += p; sold[st] += 1; lastSale = Math.max(lastSale, t); }
      else avail[st] += 1;
      tryStarts();
    }
    sampleTo(H);
    const profit = revenue - purchases - fixed;
    const soldOut = {}; for (const s in sold) if (sold[s]) soldOut[s] = sold[s];
    return { profit, revenue, purchases, fixed, cash_floor: low, cash_floor_minute: lowT,
             final_cash: cash - fixed, makespan, last_sale: lastSale, completed,
             sold: soldOut, cash_ok: low >= -1e-6, rows, cash_days: trace };
  }

  /* runPortfolio: run all three rules from the (optionally seeded) state, score each with execute,
   * keep the best by (cash_ok, profit) -- exactly the pipeline's greedy branch. */
  function runPortfolio(brain, opts) {
    opts = opts || {};
    const rules = ["balance", "finish", "drum"];
    const out = {};
    let best = null;
    for (const r of rules) {
      const g = seqGreedy(brain, r, opts);
      const sc = execute(brain, g.queues, opts);
      out[r] = { score: sc, nextJob: g.nextJob, queues: g.queues };
      const keyOk = sc.cash_ok ? 1 : 0;
      if (best === null || keyOk > best.keyOk || (keyOk === best.keyOk && sc.profit > best.score.profit)) {
        best = { rule: r, keyOk, score: sc, nextJob: g.nextJob, queues: g.queues };
      }
    }
    return { best, all: out };
  }

  /* stateAt: run the plan forward and snapshot the game state as of minute T.
   * Returns a seed { avail, remaining, cash, machLast, machFree, sold, minute, currentJobs }
   * usable as seqGreedy({seed}) input for live recommendations from that point. */
  function stateAt(brain, rule, T, downed) {
    const sc = scaffold(brain), S = sc.S, H = brain.meta.H;
    const downSet = {}; if (downed) for (const k of downed) downSet[k] = true;
    const remaining = {}, Q0 = {}, avail = {}, need = {}, costOf = {}, priceOf = {}, quota = {};
    for (const s of sc.stationIds) { if (S[s].Q > 0) { remaining[s] = S[s].Q; Q0[s] = Math.max(1, S[s].Q); } }
    for (const s in S) { avail[s] = S[s].wip; need[s] = S[s].station_inputs || {}; costOf[s] = S[s].raw_cost || 0; priceOf[s] = S[s].price; quota[s] = S[s].quota || 0; }
    let cash = brain.meta.init_cash;
    const machFree = {}, machLast = {}; for (const m of sc.machines) { machFree[m.key] = 0; machLast[m.key] = null; }
    const dg = drumGroup(brain, sc, remaining);
    const sold = {}; const evts = new Heap(); let seq = 0, t = 0;

    function pick(m) {
      const g = m.g; let best = null, bestS = null;
      for (const s of sc.byGroup[g]) {
        if ((remaining[s] || 0) <= 0) continue;
        let ok = true; for (const i in need[s]) if (avail[i] < need[s][i]) { ok = false; break; }
        if (!ok) continue;
        const c = costOf[s]; if (cash < c - EPS) continue;
        const setup = (machLast[m.key] !== s) ? S[s].setup : 0;
        if (t + setup + S[s].proc > H + EPS) continue;
        const frac = (Q0[s] - remaining[s]) / Q0[s]; let key;
        if (rule === "balance") key = [Math.floor(frac * 10), S[s].T, setup === 0 ? 0 : 1];
        else if (rule === "drum") { const band = (g === dg) ? 2 : 10; key = [Math.floor(frac * band), setup === 0 ? 0 : 1, S[s].T]; }
        else key = [setup === 0 ? 0 : 1, S[s].T, -remaining[s]];
        if (best === null || cmp(key, best) < 0) { best = key; bestS = s; }
      }
      return bestS;
    }
    function tryStarts() {
      let prog = true;
      while (prog) { prog = false;
        for (const m of sc.machines) {
          if (downSet[m.key] || machFree[m.key] > t) continue;
          const s = pick(m); if (s === null) continue;
          for (const i in need[s]) avail[i] -= need[s][i];
          cash -= costOf[s];
          const setup = (machLast[m.key] !== s) ? S[s].setup : 0;
          const fin = t + setup + S[s].proc;
          machLast[m.key] = s; machFree[m.key] = fin; remaining[s] -= 1; seq += 1;
          evts.push([fin, seq, s]); prog = true;
        }
      }
    }
    tryStarts();
    while (evts.size()) {
      if (evts.a[0][0] > T + EPS) break;        // next completion is past T -> stop, snapshot is as of now
      const e = evts.pop(); t = e[0]; const s = e[2];
      if (priceOf[s] != null && (sold[s] || 0) < quota[s]) { cash += priceOf[s]; sold[s] = (sold[s] || 0) + 1; }
      else avail[s] += 1;
      tryStarts();
    }
    const currentJobs = {}, pendingEvents = [];
    for (const m of sc.machines) if (machFree[m.key] > T + EPS && machLast[m.key]) {
      currentJobs[m.key] = { station: machLast[m.key], freeAt: machFree[m.key] };
      pendingEvents.push([machFree[m.key], machLast[m.key]]);
    }
    return { avail, remaining, cash, machLast, machFree, sold, minute: T, currentJobs, pendingEvents, t: T };
  }

  const api = { seqGreedy, execute, runPortfolio, stateAt, remainingFixed };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.Copilot = api;
})(typeof window !== "undefined" ? window : this);
