"""
phase2/vrp.py : Phase 2 を配送計画問題（一般化 VRP）として OR-Tools で解く

  対応（配布データでは 1 回の飛行で 1 基しか回れないので, ドローンは「顧客の近くでの作業」として扱える）
    顧客          = 回復できる通信断センサー
    訪問先の候補   = そのセンサーへの飛行（離陸地点 × センサー）. 顧客ごとに候補から 1 つだけ訪れる（一般化 VRP, AddDisjunction）
    車両・デポ     = ドック搭載車・拠点（複数デポ）. 終点は「最後の回復」で止まる仮想の点
    容量          = 1 台の飛行回数（5 回, 予備バッテリーを積めば 9 回）
    目的          = 回らない顧客に大きな罰金（回復数の最大化）+ 全車の終了時刻の最大（global span = 完了時刻）

  辺の所要時間（充電の待ちも辺に入れられる. 充電は移動中も進むため）
    拠点 → 飛行 b       : 走行時間 + 離陸準備
    飛行 a → 飛行 b     : a の飛行時間 + max(走行時間 + 離陸準備, 充電)    （同じ離陸地点なら max(0, 充電)）
    飛行 a → 終点       : a でセンサーを回復するまでの時間（帰りの飛行は完了時刻に入れない）
    これで各飛行の「開始時刻」がちょうど時間の累積になり, 終点の累積 = その車の最後の回復時刻になる.

  予備バッテリー: どの車に積むかを全通り試す（同じ拠点の車は同じなので, 拠点の組み合わせだけ. 予備 2 個・拠点 3 か所なら 6 通り）.
  2 基以上を回る飛行は使わない（その条件では一般化 VRP にならない. 列の方式の exact.py を使う）.
  解は最後に model.evaluate（全手法共通の評価器）で採点する.
"""
import itertools
import time

import numpy as np

SCALE = 100            # OR-Tools は整数なので, 時間を 0.01 分単位にする
BIG = 10 ** 7          # 行けない辺
PENALTY = 10 ** 9      # 回らない顧客 1 基あたりの罰金（どんな完了時刻より大きい → 回復数が先）


def _spare_options(I):
    """予備バッテリーを積む車の選び方（拠点の組み合わせ）. 戻り値: 予備を積む車 tid の集合のリスト"""
    from exact import truck_classes
    classes = truck_classes(I)
    s = max(0, I.spares_left)
    opts = set()
    k = min(s, sum(len(g) for g in classes))
    for combo in itertools.combinations_with_replacement(range(len(classes)), k):
        cnt = {c: combo.count(c) for c in set(combo)}
        if any(cnt[c] > len(classes[c]) for c in cnt):
            continue
        opts.add(frozenset(t.tid for c, n in cnt.items() for t in classes[c][:n]))
    return sorted(opts, key=len) or [frozenset()]


def _solve_once(I, spare_tids, time_limit, seed=0, deadline=None, hint=None, soft=True, meta="GUIDED_LOCAL_SEARCH"):
    from ortools.constraint_solver import pywrapcp, routing_enums_pb2
    import model as M
    T = I.trucks
    fl = [fi for fi, f in enumerate(I.flights) if len(f["sensors"]) == 1]
    depots = sorted({t.node for t in T})
    dpos = {v: i for i, v in enumerate(depots)}
    END = len(depots)
    F0 = END + 1                                     # 飛行の番号の始まり
    N = F0 + len(fl)
    charge = M.CHARGE_MIN

    def tt(i, j):
        """i → j の所要時間 [分]（行けなければ None）"""
        if j < END:
            return None
        if i < END:
            if j == END:
                return 0.0
            d = I.drive_from[depots[i]][I.flights[fl[j - F0]]["node"]]
            return float(d) if np.isfinite(d) else None
        if i == END:
            return None
        a = I.flights[fl[i - F0]]
        if j == END:
            return float(a["offset"][0])
        if i == j:
            return 0.0
        b = I.flights[fl[j - F0]]
        if a["sensors"] == b["sensors"]:
            return None
        d = I.drive(a["node"], b["node"]) if a["node"] != b["node"] else 0.0
        if not np.isfinite(d):
            return None
        return a["dur"] + max(d, charge)

    mat = np.full((N, N), BIG, dtype=np.int64)
    for i in range(N):
        for j in range(N):
            v = tt(i, j)
            if v is not None:
                mat[i, j] = int(round(v * SCALE))
    starts = [dpos[t.node] for t in T]
    ends = [END] * len(T)
    mgr = pywrapcp.RoutingIndexManager(N, len(T), starts, ends)
    rt = pywrapcp.RoutingModel(mgr)
    cb = rt.RegisterTransitCallback(lambda a, b: int(mat[mgr.IndexToNode(a), mgr.IndexToNode(b)]))
    rt.SetArcCostEvaluatorOfAllVehicles(cb)
    rt.AddDimension(cb, 0, BIG, True, "time")
    td = rt.GetDimensionOrDie("time")
    if deadline is None:
        td.SetGlobalSpanCostCoefficient(1000)        # 完了時刻（全車の終了時刻の最大）を主に, 合計は同点の決め手
    else:
        for v in range(len(T)):                      # 締切: 全車が deadline までに最後の回復を終える（判定問題）
            if soft:                                 # 超えた分に罰金（局所探索が動きやすい）. 罰金 0 の解が見つかれば締切を守れた
                td.SetCumulVarSoftUpperBound(rt.End(v), int(deadline * SCALE), 1000)
            else:
                td.CumulVar(rt.End(v)).SetMax(int(deadline * SCALE))
    dem = rt.RegisterUnaryTransitCallback(lambda a: 0 if mgr.IndexToNode(a) < F0 else 1)
    caps = [t.cap(True) if t.tid in spare_tids else t.cap(False) for t in T]
    rt.AddDimensionWithVehicleCapacity(dem, 0, caps, True, "count")
    by_sensor = {}
    for k, fi in enumerate(fl):
        by_sensor.setdefault(I.flights[fi]["sensors"][0], []).append(mgr.NodeToIndex(F0 + k))
    for j in I.recoverable:
        if j in by_sensor:
            rt.AddDisjunction(by_sensor[j], PENALTY, 1)
    # 行けない辺を使わない（BIG の辺は禁止）
    for i in range(N):
        bad = [j for j in range(N) if mat[i, j] >= BIG and j != i]
        if i >= F0 and bad:
            idx = mgr.NodeToIndex(i)
            for j in bad:
                if j >= F0:
                    rt.NextVar(idx).RemoveValue(mgr.NodeToIndex(j))
    p = pywrapcp.DefaultRoutingSearchParameters()
    p.first_solution_strategy = routing_enums_pb2.FirstSolutionStrategy.PARALLEL_CHEAPEST_INSERTION
    p.local_search_metaheuristic = getattr(routing_enums_pb2.LocalSearchMetaheuristic, meta)
    p.time_limit.FromMilliseconds(max(200, int(time_limit * 1000)))
    if hint:
        rt.CloseModelWithParameters(p)
        init = rt.ReadAssignmentFromRoutes([[mgr.NodeToIndex(F0 + fl.index(f)) for f in hint.get(t.tid, []) if f in fl]
                                            for t in T], True)
        sol = rt.SolveFromAssignmentWithParameters(init, p) if init is not None else rt.SolveWithParameters(p)
    else:
        sol = rt.SolveWithParameters(p)
    if sol is None:
        return None
    plan = {t.tid: [] for t in T}
    for v, t in enumerate(T):
        idx = rt.Start(v)
        while not rt.IsEnd(idx):
            n = mgr.IndexToNode(idx)
            if n >= F0:
                plan[t.tid].append(fl[n - F0])
            idx = sol.Value(rt.NextVar(idx))
    return plan


def solve_vrp(I, budget=30.0, seed=0, log=None, bisect=True):
    """予備バッテリーの積み方を全通り試し, 共通の評価器で最良の計画を返す. 戻り値: plan, info
    bisect=True: まず完了時刻の最小化で解き, そのあと締切 T を二分探索する（T までに全員が終わるか, を OR-Tools で判定）.
    「全車の最大」を目的にした局所探索は改善が止まりやすいので, 締切を制約にして判定問題として解く方が強い"""
    t0 = time.time()
    if not I.recoverable:
        return {t.tid: [] for t in I.trucks}, dict(options=0)
    opts = _spare_options(I)
    best, bkey, hist = None, None, []

    def consider(p, st, tag):
        nonlocal best, bkey
        if p is None:
            return None
        e = I.evaluate(p)
        k = (-e["recovered"], 0 if e["feasible"] else 1, e["makespan"])
        hist.append(dict(段階=tag, 予備を積む車=sorted(st), 回復数=e["recovered"], 完了時刻=round(e["makespan"], 2)))
        if log:
            log(hist[-1])
        if bkey is None or k < bkey:
            best, bkey = p, k
        return k

    # 1) 予備の積み方ごとに, 完了時刻の最小化で初期解（予算の 30%）
    first = max(0.3, budget * 0.3 / len(opts))
    for st in opts:
        consider(_solve_once(I, st, first, seed), st, "初期解")
    if not bisect or best is None:
        return best, dict(options=len(opts), history=hist, sec=round(time.time() - t0, 1))
    # 2) 締切 T の二分探索（最良の積み方で. 全基回復できる場合だけ）
    if bkey[0] != -len(I.recoverable):
        return best, dict(options=len(opts), history=hist, sec=round(time.time() - t0, 1))
    st_best = next(frozenset(h["予備を積む車"]) for h in reversed(hist) if h["完了時刻"] == round(bkey[2], 2))
    lo, hi = I.lower_bound(), bkey[2]
    while hi - lo > 0.05 and time.time() - t0 < budget - 0.3:
        T = (lo + hi) / 2
        left = budget - (time.time() - t0)
        p = _solve_once(I, st_best, min(max(0.5, budget / 8), left), seed, deadline=T, hint=best)
        k = consider(p, st_best, f"締切 {T:.1f}")
        if k is not None and k[0] == -len(I.recoverable) and k[2] <= T + 1e-6:
            hi = k[2]
        else:
            lo = T
    return best, dict(options=len(opts), history=hist, sec=round(time.time() - t0, 1), lower=round(lo, 2))


if __name__ == "__main__":
    import sys, os
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from real import RealWorld, RealInstance, load_sample
    rw = RealWorld()
    I = RealInstance(rw, load_sample())
    for B in (5, 30):
        p, info = solve_vrp(I, B, log=print)
        e = I.evaluate(p)
        print(B, "秒: 回復", e["recovered"], "完了", round(e["makespan"], 2), info["sec"], "秒")
