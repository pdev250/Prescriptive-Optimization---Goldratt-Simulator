# Goldratt_M4_FixedDays: mathematical review of the 10 recommendations (v6)

Scope: per-unit non-time-indexed MILP (`Per_Unit_Model/unit_model.py`, `CPP_Model/src/unit_model.hpp`), loaders, JSON inputs.
Primary objective is unchanged everywhere: maximise revenue - raw purchases - fixed expense.
Status key: VALIDATED (proved and tested, implemented), CORRECTED (idea valid only after a fix, implemented with the fix),
INVESTIGATE (not implemented / not claimed). Test evidence is in `results/` and in the change log.

## Notation
Unit (s,j): j-th production unit of station s. a[s,j] existence (nested: a[s,j] <= a[s,j-1]). S[s,j] start (time-ordered in j).
p_s processing time, sigma_g setup of machine group g, Z = S + p. Mg = machines of the group. L, T lead/tail times from the data.
lb(s,j), ub(s,j): the actual bounds of the variable S[s,j]. ub = H - T_s - p_s.

## 1. Machine-group setup  -- VALIDATED (implemented, Python + C++)
Rule: sigma is a property of the group. Loader: sigma_station := resourceInfo[g].setupTimeConfig mean; station-level setupConfig is
never read for optimisation (a disagreement is recorded in `Instance.setup_conflicts`).
Model semantics already matched the requested rule: a route start pays sigma_{g}; an arc u->v pays sigma_g if station(u) != station(v),
0 if the same station. With one sigma per group the triangle inequality sigma(u,w) <= sigma(u,v)+sigma(v,w) holds, which is used in
the "no unused units" argument (section 5).
Datasets: conflicts exist only in Params-LR12 and Params-LR14 (group 0 had setup 0 while stations carried 3/4/5, consistent within each
group). Their GROUP config was set to the intended value so the verified optima (LR12 1248 @H=90, LR14 708 @H=80) are unchanged.
LR13 has no station/group conflict (g0 = 2, g1 = 3) and was not modified. All other files have station = group.
The JS simulator reads per-node setupConfig; for simulator parity keep node values equal to the group value (true for every file now).

## 2. Demand cuts -- VALIDATED as redundant, removed
Constraint: sum_{d,q} sv[i,q,d] <= wip_i + sum_j a[i,j] for a source node i.
Every supply unit q of a node that has sales already has  sum(use of q) <= ex_q  (ex_q = 1 for WIP, a[i,j] for production), and sv[i,q,d]
is part of use(q). Summing those inequalities over q gives exactly the cut, so the cut is the aggregate of existing rows: it is implied.
It adds one dense row per source, no new information, and (reported) hurt SCIP. Removed from Python, C++, CLI and suite.
Unchanged: demand ceilings (sum sv <= demand_d), material matching (sum r = coef*a), use-once rows, arc/route rows, cash rows.

## 3. fix-cash -- VALIDATED, retained unchanged
z[p,e] = 1 means "purchase p is charged before the cash test at purchase e". The model forces z=1 whenever p exists and S[p] <= S[e]+tie
(constraint S[p]-S[e] + M z + M(1-a[p]) >= DELTA). fix_cash sets z[p,e] = 1 only for p, e of the SAME station with j_p < j_e.
 - chronology: S[s,j_p] <= S[s,j_e] is enforced by time-ordering, so the forced-1 case really holds;
 - simultaneous purchases: ties are counted as "before" by the original rule, consistent with z=1;
 - inactive units: if e exists then every j_p < j_e exists (nested), so charging p is right; if e is inactive the cash row is relaxed by
   Mc (>= init - sum of all counted purchases) so a forced z=1 on a non-existing p cannot cut anything;
 - cash availability: the row is unchanged, so no feasibility is lost.
No extra fixing (e.g. across stations) is introduced: across stations the order is a decision (S values), not a given.

## 4. Material readiness in the core -- CORRECTED then VALIDATED (implemented as core, with an unconditional bound)
ready[s,j] = max of
  (i) L_s; (ii) machine chain  L_s + floor(j/Mg) p_s  (from S[j] >= S[j-Mg] + p); (iii) group setup sigma (first unit of s on any machine pays it,
  and S[s,j] >= S[s,0]); (iv) material counting bound: units s_0..s_j consume coef*(j+1) units of input i; opening WIP covers at most wip_i, so at least
  n = coef*(j+1) - wip_i production units of i are consumed; n distinct units have a maximal index >= n-1; that unit completes at >= ready[i,n-1]+p_i
  and is consumed by some s_k, k <= j, so S[s,j] >= S[s,k] >= that completion.
Points checked: upstream chains (induction in topological order); several identical machines (chain uses Mg); WIP (n shrinks); shared suppliers /
routing (the argument counts units, never says WHICH consumer takes which); coef > 1 (n scales with coef); switching setups (only added to delay, so omitting
them keeps the bound a lower bound); sold units (selling a unit only makes more production necessary, never fewer); supply shortage (index clipped, weaker but valid).
CORRECTION to the old code: it enforced the bound only as S >= ready*a (conditional) but then derived big-M values from a different est(). In a
schedule where a unit is inactive its S is a free variable, so a bound that is only conditional cannot be used in a big-M. v6 turns ready into a
plain VARIABLE lower bound (lb = min(ready, ub); if ready > ub the unit can never exist and a is fixed to 0).
Lemma (dummy extension). Take any feasible schedule of the reference model and put every inactive S[s,j] := ub_s. Then: time order holds (inactive units have the
highest indices and ub is the largest value); every arc / material / cash / mcut row containing an inactive unit is relaxed by its switch, with a big-M that is valid on
the whole variable box (section 5); lb <= ub by construction. So no reference-feasible schedule is lost and objective values are identical.

## 5. Big-M tightening in the core -- CORRECTED then VALIDATED
General rule used for every big-M: for  lhs >= rhs - M(1-switch),  the smallest valid M is  rhs - min over the variable box of lhs  (clipped at 0).
Validity then only needs "the box contains every feasible point", which section 4's lemma gives. Revised constants:
 - arc u->v: S_v - S_u >= p_u + sigma(u,v) - M(1-x):  M = max(0, ub_u + p_u + sigma - lb_v)
 - mcut: S_j >= S_{j-Mg} + p - M(1-a_j):  M = max(0, ub_{j-Mg} + p - lb_j)   (row dropped if M = 0: already true on the box)
 - route start: S_v >= sigma - M(1-xs):  M = max(0, sigma - lb_v); with ready including sigma this is 0 and the row disappears
 - material: Z_q - S_{c,k} <= M(1-r) (and the ordered-matching version with a[c,k]):  M = max(0, ub_q + p_q - lb_{c,k})
 - cash timing of a sale: Z_q - S_e <= M(1-y):  M = max(0, ub_q + p_q - lb_e); y is dropped if lb_q + p_q > ub_e (sale can never be before e)
 - cash order: S_p - S_e + M z + M(1-a_p) >= DELTA:  M = max(0, DELTA - (lb_p - ub_e)); z is dropped if M = 0 (p always strictly after e)
 - cash row for purchase e: LHS >= -Mc_e(1-a_e):  Mc_e = max(0, sum of cost of the purchases that still have a z variable - init)
Answers to the specific questions:
 * Is the earliest-start bound valid for inactive units? Only as a variable bound (section 4). The old conditional form was not usable for big-M.
 * Are latest-start bounds from downstream paths valid for all production decisions? ub = H - T_s - p_s with T_s the SHORTEST downstream
   path. It is valid for every unit that is eventually used (consumed or sold). It does restrict unused production and closing WIP: a unit
   that cannot reach a sale by H cannot exist in the model. This costs nothing for the primary objective or for minimum setup: deleting a
   never-used unit from any schedule keeps it feasible (frees machine time, removes a purchase, and does not increase setup because
   sigma(u,w) <= sigma(u,v)+sigma(v,w) for the unit v removed between u and w, group-level sigma), cash never gets worse, and profit does not decrease.
   For the TERTIARY objective unused units are exactly what we want to avoid, so the same bound is harmless there as well. It is NOT valid
   to read the model as a simulator of arbitrary closing stock: models with the bound cannot represent units made too late to be used.
 * Setup durations and horizon: both enter lb/ub (ready includes sigma, ub includes H and T).
 * Cash big-M: tightened per event (Mc_e) and the z / y indicators that cannot be 1 are removed.
Reference formulation retained: `Per_Unit_Model/unit_model_reference.py` (plain big-M = H, conditional bounds, flags off by default) and
`build_unit_model(..., mat_ready=False, tight_m=False)`; C++ `--no-mat-ready --no-tight-m`.

## 6. Hierarchical objectives -- IMPLEMENTED in Python (`lexi.py`), see change log for test evidence
Stage 1: max profit P1. Stage 2: min total setup duration subject to profit >= P1 - tol. Stage 3: min time-integrated WIP subject to profit and setup preserved.
Setup duration = sum_v sigma_v xs[v] + sum over arcs between different stations sigma_v x[u,v]  (linear in existing variables).
Tertiary recommendation: WIP_time = integral over [0,H] of total intermediate inventory (units*minutes), including units still in stock at H.
Identity (per node i): every supply unit is held from its completion to the time it leaves: a consumed unit leaves at the START of its consumer unit
(all coef inputs of a consumer unit leave together), a sold unit leaves at completion, an unused unit leaves at H. Summing over supply units:
  WIP_i = sum_c coef_ic sum_k S[c,k] a[c,k] + H closing_i - sum_{unsold production j} Z[i,j],
  closing_i = wip0_i + sum_j a[i,j] - sum_c coef_ic sum_k a[c,k] - sold_i.
The routing variables r drop out, so the tertiary objective needs only 2 continuous helpers per unit (F ~ S*a, pushed down; h ~ Z*(a - sold), pushed up).
Why this form: it rewards late release (flow through, drum-buffer-rope), penalises unused production and closing stock, and has no machine-utilisation term,
so non-bottleneck stations are not pushed to produce. Completion times are not added (they would push production early, against WIP). Alternatives considered
and rejected: sum of completion times (rewards early production), maximise utilisation (explicitly excluded), count of units (ignores timing).
Tolerances: money and setups are integers in every dataset, so the preserved-value constraint uses tol = 0.5 (equivalent to >= the integer optimum) and otherwise 1e-6 relative.
If a stage stops at its time limit it preserves the INCUMBENT and is reported as not proven; stage 1 always runs with gap 0.

## 7. Dropping the consumer index k from r[i,q,c,k] -- INVESTIGATE, not recommended now
The row "unit q reaches consumer unit k only if Z_q <= S_{c,k}" is an order relation between q and k. Replacing r[i,q,c,k] by r[i,q,c] needs, for each consumer c, the
rank of q among the units routed to c (N_c(q) = cumulative count, linear) and the condition Z_q <= S[c, ceil(N_c(q)/coef)-1]; expressing "S at a variable index" or
"Z_q <= S_{c,k}" for the right k needs an indicator for every (q,k) pair again (or a time-indexed formulation). So the binary count of that part does not drop, and
LP strength is not better (the rank indicators carry the same big-M). Only single-consumer nodes without sales are collapsed today (ordered matching), which is already exact.
Measured on the toy suite the arcs x dominate (e.g. LR2: 1232 of 1504 variables) so the routing variables are not the bottleneck. A cumulative-flow alternative
(coverage rows count completed units by each consumer start) is possible only with the same (q,k) timing indicators. Not implemented; keep r[i,q,c,k].

## 8. Machine allocation / sequencing -- VALIDATED (equivalence argument + tests)
Pooled formulation: one arc set per group, sum xs <= M, in-degree = out-degree = a[v], time strictly increases along arcs (p > 0) so there are no cycles; the arcs therefore
decompose into at most M chains = M machine routes; conversely any M-machine schedule gives such arcs. Hence pooled == explicit machine indexing (explicit keeps M copies and
identical-machine load ordering as symmetry breaking). All stations of a group share the same arc set, so they compete for the same machines; allocation and sequence
are decided jointly because the arcs choose the route and the start times respond to the material rows. Test evidence: pooled vs unpooled equality on random instances and
controlled instances (see change log).

## 9. Documentation notation -- see `docs/V6_Formulation.md`
