# Per-unit MILP: formulation v6 (clean notation)

## Sets and data
Stations s (topological order), machine groups g(s) with Mg machines and ONE setup time sigma_g. p_s processing time. Units j = 0..U_s-1 of station s (U_s from the
data-derived bounds). coef_{i,c} units of input i per unit of c (general; coef = 1 in every Goldratt case now). wip_i opening WIP of node i. Raw cost, product price and demand as in the data.

## Variables
| Symbol | Type | Meaning |
|---|---|---|
| a[s,j] | B | unit exists; a[s,j] <= a[s,j-1] |
| S[s,j] | R, [lb,ub] | start time; S[s,j] >= S[s,j-1]; lb = ready (core), ub = H - T_s - p_s |
| xs[v], xt[v] | B | v is the first / last unit on a machine route |
| x[u,v] | B | v runs right after u on one machine (u,v same station: only j_u < j_v) |
| r[i,q,c,k] | B | supply unit q of node i feeds unit k of station c (only for nodes with several consumers or sales) |
| sv[i,q,d] | B | supply unit q of node i is sold to product d |
| y[sale,e], z[p,e] | B | cash-ordering indicators for purchase event e (only if cash can bind) |
Direct supplier-consumer matching (coef = 1, one consumer, no sales): unit k of c takes supply unit k of i. No variable. Section "ordered matching" in the code does this for any coef
(unit k takes supply units k*coef .. k*coef+coef-1), which for coef = 1 is exactly the direct matching. For nodes with several consumers or direct sales r and sv are needed.

## Constraints (profit objective unchanged)
1. Existence/order: a[s,j] <= a[s,j-1]; S[s,j] >= S[s,j-1]; lb(s,j) <= S[s,j] <= ub(s,j).
2. Machine chain: S[s,j] >= S[s,j-Mg] + p_s - M(1-a[s,j]).
3. Routes (pooled): sum_v xs[v] <= Mg (per group); sum of in-arcs (xs + x) = a[v]; sum of out-arcs (xt + x) = a[v];
   S_v >= S_u + p_u + sigma(u,v) - M(1-x[u,v]), sigma(u,v) = 0 if same station else sigma_g; S_v >= sigma_g - M(1-xs[v]) (redundant once lb >= sigma).
   Explicit machine indexing replaces the single arc set by Mg copies with one start per machine, flow conservation per machine and busy-time ordering (symmetry break).
4. Material: sum_{q,k'} r[i,q,c,k] = coef_{i,c} a[c,k]; each supply unit used at most once (r + sv <= ex_q); r=1 => Z_q <= S[c,k]; ordered nodes use the fixed matching.
5. Sales: sum_{i,q} sv[i,q,d] <= demand_d (market ceiling, unchanged).
6. Group capacity cut: sum p_s a <= Mg (t2 - t1).
7. Cash: for every purchase event e (a unit of a station that buys raw material):
   init + sum revenue of sales completed <= S_e - sum cost of purchases made <= S_e  >= 0 (big-M relaxed when a[e]=0); final row with the fixed expense.
Objective: max  sum price*sv - sum cost*a - fixed.

## Machine indexing: pooled vs explicit
Pooled: one arc set per group, at most Mg route starts. Explicit: Mg arc sets. Equivalent (in-degree = out-degree = a, time strictly increases along arcs so no cycles, hence at most Mg chains).
Pooled is the default because explicit multiplies xs, xt and x by Mg and only adds symmetry.

## Variable count (checked to be exact against the model, tools/varcount.py)
Let N_g = sum of U_s over stations of group g, sup_i = wip_i + U_i, E = sum of U_s over stations that buy raw material, nsales = number of sv variables.
| Block | Count (pooled) | Count (explicit, Mg machines) |
|---|---|---|
| production a and start S | 2 sum_s U_s | same |
| route start xs, route end xt | 2 N_g per group | 2 Mg N_g |
| sequencing arcs x | N_g(N_g-1) - sum_{s in g} U_s(U_s-1)/2 | Mg times that |
| material routing r | sum over non-ordered i of sup_i * sum_{c consumer of i} U_c | same |
| sales sv | sum_i sup_i * (number of products that sell i) | same |
| cash y | E * nsales (reduced by v6 where a sale can never precede e) | same |
| cash z | E * E (reduced by v6 where a purchase can never precede e) | same |
| lexicographic stage 3 helpers F, h | 2 sum_s U_s (continuous) | same |
Arcs x dominate everything except in cash-heavy models, where y and z (quadratic in purchases) take over.
