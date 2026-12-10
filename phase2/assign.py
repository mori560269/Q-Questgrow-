"""
phase2/assign.py : 割当て問題として解く（「それ本当に配送計画問題？」の捉え直し）

  1 回の飛行で 1 基しか回れないので, 計画は「センサー j を, 車 t の k 番目の飛行で回る」という割当てでほぼ決まる.
    e[t,k,j] = センサー j を車 t の k 番目の飛行で回復できる最も早い時刻の見積もり（real.slot_lower_bound と同じ動的計画法）
  1. 締切 T を決め, e ≤ T の辺だけで「全センサーを, 異なる (車, 枠) に割り当てる」最小費用流を解く（費用 = e. 早い割当てを優先）.
     予備バッテリーで増える枠（6〜9 回目）は, 全車合わせて 4 × 予備の数まで（ハブを通す）.
  2. 割当てから計画を作る（各センサーは e を実現した飛行を使う）. 各車の停車順は共通の評価器が最適化する. 最後に短い局所探索.
  3. 各 T で, 割当て → 正確な評価 → T に間に合わなかった (センサー, 車, その枠以降) を禁止して作り直す, を繰り返す
     （e は直前の飛行を最も都合よく仮定した見積もりなので, 実際の順番では遅れることがある）.
  4. T は下界（流れが通る最小の T）から, 割当ての候補時刻を順に上げていき, 見つけた最良の完了時刻を T が超えたら止める.
  見積もり e は下界なので, 流れが通らない T では計画は存在しない（= 下界も同時に分かる）.
  2 基以上を回る飛行は使わない（1 基の飛行だけ）.
"""
import time

import numpy as np

import solvers as S


def slot_edges(I):
    """[(センサーの位置, 車の番号, 枠 k, e, その e を実現する飛行)]"""
    import model as M
    J = list(I.recoverable)
    jpos = {j: i for i, j in enumerate(J)}
    fl_all = [fi for fi, f in enumerate(I.flights) if len(f["sensors"]) == 1]
    E = []
    for ti, tr in enumerate(I.trucks):
        S1 = {}
        for fi in fl_all:
            d = I.drive_from[tr.node][I.flights[fi]["node"]]
            if np.isfinite(d):
                S1[fi] = max(tr.t0 + d, tr.ready)
        fl = list(S1)
        LB = dict(S1)
        for k in range(1, tr.cap(True) + 1):
            if k > 1:
                new = {}
                for fi in fl:
                    best = np.inf
                    for gi in fl:
                        if gi == fi:
                            continue
                        vg, vf = I.flights[gi]["node"], I.flights[fi]["node"]
                        dv = I.drive(vg, vf) if vg != vf else 0.0
                        best = min(best, LB[gi] + (0.0 if getattr(I, "no_wait", False) else I.flights[gi]["dur"]) + max(dv, M.CHARGE_MIN))
                    new[fi] = max(S1[fi], best)
                LB = new
            bestj = {}
            for fi in fl:
                f = I.flights[fi]
                j = f["order"][0]
                e = LB[fi] + f["offset"][0]
                if j in jpos and np.isfinite(e) and (j not in bestj or e < bestj[j][0]):
                    bestj[j] = (e, fi)
            for j, (e, fi) in bestj.items():
                E.append((jpos[j], ti, k, e, fi))
    return J, E


def _flow(I, J, E, T, banned=frozenset()):
    """e ≤ T の辺で最小費用流. 全センサーを割り当てられれば [(センサー位置, 車, 枠, 飛行)], できなければ None"""
    from ortools.graph.python import min_cost_flow
    nJ, nT = len(J), len(I.trucks)
    K = max(t.cap(True) for t in I.trucks)
    src, slot0 = 0, 1 + nJ
    hub = slot0 + nT * K
    sink = hub + 1
    mcf = min_cost_flow.SimpleMinCostFlow()
    arcs = []
    for i in range(nJ):
        mcf.add_arc_with_capacity_and_unit_cost(src, 1 + i, 1, 0)
    used = set()
    for (i, ti, k, e, fi) in E:
        if e <= T + 1e-9 and (i, ti, k) not in banned:
            a = mcf.add_arc_with_capacity_and_unit_cost(1 + i, slot0 + ti * K + k - 1, 1, int(round(e * 100)))
            arcs.append((a, i, ti, k, fi))
            used.add((ti, k))
    for (ti, k) in used:
        v = slot0 + ti * K + k - 1
        if k <= I.trucks[ti].cap(False):
            mcf.add_arc_with_capacity_and_unit_cost(v, sink, 1, 0)
        else:
            mcf.add_arc_with_capacity_and_unit_cost(v, hub, 1, 0)
    mcf.add_arc_with_capacity_and_unit_cost(hub, sink, max(0, 4 * I.spares_left), 0)
    mcf.set_node_supply(src, nJ)
    mcf.set_node_supply(sink, -nJ)
    if mcf.solve() != mcf.OPTIMAL:
        return None
    return [(i, ti, k, fi) for (a, i, ti, k, fi) in arcs if mcf.flow(a) > 0]


def solve_assign(I, budget=5.0, polish=0.5, max_tries=40, log=None):
    """戻り値: plan, info（下界・試した締切の数・時間）"""
    t0 = time.time()
    if not I.recoverable:
        return {t.tid: [] for t in I.trucks}, dict(lower=0.0, tries=0, sec=0.0)
    J, E = slot_edges(I)
    vals = sorted({e for *_, e, _ in E})
    # 流れが通る最小の T（= 下界）を二分探索
    lo, hi = 0, len(vals) - 1
    if _flow(I, J, E, vals[hi]) is None:
        # 全基は割り当てられない（車と充電回数が足りない）: 回れる数が最大になる割当て（最大流）に切り替える
        plan = S.coverage_start(I)
        if polish > 0:
            plan = S.local_search(I, plan, polish)
        return plan, dict(lower=float("inf"), tries=0, sec=round(time.time() - t0, 3), note="全基は割り当てられない（最大流の割当てに切り替え）")
    while lo < hi:
        mid = (lo + hi) // 2
        if _flow(I, J, E, vals[mid]) is not None:
            hi = mid
        else:
            lo = mid + 1
    lower = vals[lo]
    ev = S.Evaluator(I)
    best, bkey, tries = None, None, 0
    jpos = {j: i for i, j in enumerate(J)}
    K = max(t.cap(True) for t in I.trucks)
    for T in vals[lo:]:
        if tries >= max_tries or time.time() - t0 > budget or (bkey is not None and T >= bkey[2] - 1e-9):
            break
        tries += 1
        banned = set()
        # 割当て → 正確な評価 → T に間に合わなかった (センサー, 車, 枠以降) を禁止して作り直す, を繰り返す
        for _ in range(60):
            a = _flow(I, J, E, T, frozenset(banned))
            if a is None:
                break
            plan = {t.tid: [] for t in I.trucks}
            slot_of = {}
            for (i, ti, k, fi) in a:
                plan[I.trucks[ti].tid].append(fi)
                slot_of[i] = (ti, k)
            k_ = ev.key(plan)
            if bkey is None or k_ < bkey:
                best, bkey = plan, k_
            late = []
            for tr in I.trucks:
                _, rec, _ = ev.truck(tr.tid, plan[tr.tid])
                late += [jpos[j] for j, t in rec.items() if t > T + 1e-9 and j in jpos]
            if not late:
                break
            for i in late:
                ti, k = slot_of[i]
                banned.update((i, ti, kk) for kk in range(k, K + 1))
        if log:
            log(dict(T=round(T, 2), 最良=round(bkey[2], 2) if bkey else None, 禁止=len(banned)))
    t_assign = time.time() - t0
    if best is not None and polish > 0:
        best = S.local_search(I, best, polish, ev)
    return best, dict(lower=round(lower, 3), tries=tries, assign_sec=round(t_assign, 3), sec=round(time.time() - t0, 3))
