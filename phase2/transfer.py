"""
phase2/transfer.py : ドック間の飛行（別の車への着陸）を, 車どうしのやり取りまで入れて解く（v1: 2 台の機体交換）

  決まり
    ・1 台にドック 1 つ・ドローン 1 機まで. 最初は全車が充電済みの機体を 1 機持つ.
    ・飛行は「止まっている車 a から離陸 → センサー 1 基 → 止まっている車 b に着陸」. 全体で最大飛行時間以内.
    ・受け取る車 b は, 着陸の時刻に着陸地点に止まっていて, ドックが空いていること（b の機体はすでに飛び立っている）.
    ・届いた機体は受け取った車のドックで充電してから使う（充電は走行中も進む）.
    ・ドックに 1 機しか置けないので, 乗り換えは必ず入れ替わりになる. v1 では 2 台の間の交換だけを扱う:
        車 a の i 番目の飛行は車 b に降り, 車 b の j 番目の飛行は車 a に降りる.
        着陸地点 = 受け取る車の「次の飛行の離陸地点」（次の飛行がなければ, 今いる地点で待って受け取る）.
        交換した飛行の後, 離陸した車は戻りを待たずに次の地点へ向かう.

  解き方
    1. pair_schedule: 2 台の協調を, 時刻の食い違いがなくなるまで繰り返し計算する正確なシミュレーター.
    2. 「2 台ぶんの計画」（2 台の飛行の組 + 交換する飛行の組）を列として数え上げる（1 台の列はこれまでと同じ）.
    3. 古典: 集合分割 MILP で最適を証明（拠点の台数の制約で, 2 台ぶんの列は 2 台を使う）.
       QUBO: 同じ列・同じ制約の集合分割 QUBO（2 台の組み合わせそのものが変数になる）.
"""
import itertools
import time

import numpy as np

import model as M
import solvers as S


def _seq(I, ev, tid, fids):
    """車 tid が飛行の組 fids を行う順番（共通の評価器が選んだ停車順, 同じ地点では短い順）"""
    _, _, order = ev.truck(tid, list(fids))
    stops = {}
    for f in fids:
        stops.setdefault(I.flights[f]["node"], []).append(f)
    for v in stops:
        stops[v].sort(key=lambda f: I.flights[f]["dur"])
    return [f for v in order for f in stops[v]]


def _leg(I, a, b):
    """ノード a から b への直線距離 [m]"""
    return float(np.hypot(*(I.nodes[a] - I.nodes[b])))


def _swap_flight(I, f, w):
    """飛行 f を, 離陸地点 v → センサー → 着陸地点 w にしたときの (所要時間, 回復までの時間). 最大飛行時間を超えれば None"""
    P = I.P
    F = I.flights[f]
    j = F["order"][0]
    s = I.sxy[j]
    v = F["node"]
    d1 = float(np.hypot(*(I.nodes[v] - s)))
    d2 = float(np.hypot(*(I.nodes[w] - s)))
    r = P["COMM_R"]
    d1, d2 = max(0.0, d1 - r), max(0.0, d2 - r)
    if d1 + d2 > P["MAX_TRIP_M"] + 1e-6:
        return None
    dur = (d1 + d2) / P["DRONE_M_PER_MIN"] + P["HOVER_MIN"]
    if dur > P["FLIGHT_MIN"] + 1e-9:
        return None
    return dur, d1 / P["DRONE_M_PER_MIN"] + P["HOVER_MIN"]


def pair_schedule(I, ta, A, tb, B, swap=None, iters=60, land="next"):
    """2 台の協調の時刻表. A, B は各車の飛行の並び. swap = (i, j): A[i] は車 b に, B[j] は車 a に降りる（None なら交換なし）.
    land = "next": 受け取る車は次の離陸地点で受け取る / "here": 自分が機体を飛ばした地点にとどまって受け取る.
    戻り値: (各センサーの回復時刻 dict, 完了時刻) / 実行できなければ None"""
    seqs = [list(A), list(B)]
    trucks = [ta, tb]
    if not seqs[0] and not seqs[1]:
        return {}, 0.0
    n = [len(seqs[0]), len(seqs[1])]
    dur = [[I.flights[f]["dur"] for f in seqs[k]] for k in (0, 1)]
    off = [[I.flights[f]["offset"][0] for f in seqs[k]] for k in (0, 1)]
    sw = [None, None]          # sw[k] = 車 k の交換する飛行の番号
    use = [None, None]         # use[k] = 車 k が交換で届いた機体を使う飛行の番号（なければ None）
    wait_at = [None, None]     # wait_at[k] = 車 k が相手の機体を受け取る地点に着く飛行の番号（arrive を使う）
    if swap is not None:
        sw = [swap[0], swap[1]]
        for k in (0, 1):
            o = 1 - k
            nxt = sw[o] + 1 if sw[o] + 1 < n[o] else None      # 受け取る車 o が次に飛ぶ番号
            use[o] = nxt
            wait_at[o] = (nxt if nxt is not None else sw[o]) if land == "next" else sw[o]
            w = I.flights[seqs[o][wait_at[o]]]["node"]          # 着陸地点
            sf = _swap_flight(I, seqs[k][sw[k]], w)
            if sf is None:
                return None
            dur[k][sw[k]], off[k][sw[k]] = sf
    setup, charge = I.setup, M.CHARGE_MIN
    St = [[0.0] * n[0], [0.0] * n[1]]          # 離陸時刻
    Ar = [[0.0] * n[0], [0.0] * n[1]]          # その飛行の離陸地点に着いた時刻（準備の前）
    for _ in range(iters):
        changed = False
        for k in (0, 1):
            o = 1 - k
            tr = trucks[k]
            t, ready, pos = tr.t0, tr.ready, tr.node
            prev = None
            for i, f in enumerate(seqs[k]):
                v = I.flights[f]["node"]
                if v != prev:
                    t += (I.drive(pos, v) - setup) if pos != v else 0.0
                    arr = t
                    t += setup
                    pos = v
                else:
                    arr = Ar[k][i - 1]
                prev = v
                st = max(t, ready)
                if use[k] == i:                                   # 交換で届いた機体: 着陸 + 充電の後
                    st = max(st, St[o][sw[o]] + dur[o][sw[o]] + charge)
                if sw[k] == i:                                    # 交換の飛行: 相手が着陸地点にいて, ドックが空いていること
                    st = max(st, Ar[o][wait_at[o]] - dur[k][i], St[o][sw[o]] - dur[k][i])
                if abs(st - St[k][i]) > 1e-9 or abs(arr - Ar[k][i]) > 1e-9:
                    changed = True
                St[k][i], Ar[k][i] = st, arr
                if sw[k] == i:
                    # 機体は相手に降りる. "next" なら戻りを待たずに出発. "here" なら相手の機体が降りるまでこの地点で待つ
                    t = st if land == "next" else max(st, St[o][sw[o]] + dur[o][sw[o]])
                    ready = -np.inf                               # 次の飛行の待ちは use[k] の条件で入れる
                else:
                    t = st + (0.0 if getattr(I, "no_wait", False) else dur[k][i])
                    ready = t + charge
        if not changed:
            break
    else:
        return None
    # 整合の確認: 着陸の時刻に, 受け取る車が着陸地点にいて, ドックが空いている
    if swap is not None:
        for k in (0, 1):
            o = 1 - k
            land = St[k][sw[k]] + dur[k][sw[k]]
            if Ar[o][wait_at[o]] > land + 1e-6 or St[o][sw[o]] > land + 1e-6:
                return None
            if use[o] is not None and St[o][use[o]] < land + charge - 1e-6:
                return None
    rec = {}
    for k in (0, 1):
        for i, f in enumerate(seqs[k]):
            rec[I.flights[f]["order"][0]] = St[k][i] + off[k][i]
    return rec, max(rec.values())


def check_no_swap(I, ev, plan):
    """交換なしの pair_schedule が共通の評価器と一致するか（テスト用）"""
    trucks = [t for t in I.trucks if plan.get(t.tid)]
    worst = 0.0
    for a, b in zip(trucks[0::2], trucks[1::2]):
        A = _seq(I, ev, a.tid, plan[a.tid]); B = _seq(I, ev, b.tid, plan[b.tid])
        rec, m = pair_schedule(I, a, A, b, B, None)
        m_ref = max(ev.truck(a.tid, plan[a.tid])[0], ev.truck(b.tid, plan[b.tid])[0])
        worst = max(worst, abs(m - m_ref))
    return worst


# ---------------------------------------------------------------------- 2 台ぶんの列と, 集合分割（MILP・QUBO）
def build_columns(I, UB, slack=15.0, time_limit=120.0, log=None, lands=("next", "here")):
    """1 台の列（完了 ≤ UB）と, 交換で完了 ≤ UB になる 2 台ぶんの列.
    戻り値: cols = [dict(use={拠点の番号: 台数}, flights={車の役: 飛行}, sensors, m, swap)], classes"""
    from exact import truck_classes, enumerate_columns, reduce_columns
    t0 = time.time()
    classes = truck_classes(I)
    ev = S.Evaluator(I)
    raw, _ = enumerate_columns(I, UB + slack, time_limit=time_limit * 0.5)
    raw = [c for c in reduce_columns(I, raw) if not c[3]]          # v1: 予備バッテリーが要る列は使わない
    sens = lambda comb: frozenset(I.flights[f]["order"][0] for f in comb)
    cols = []
    for ci, comb, m, _ in raw:
        if m <= UB + 1e-9:
            cols.append(dict(use={ci: 1}, flights=[(ci, comb)], sensors=sens(comb), m=m, swap=None))
    by = {}
    for c in raw:
        by.setdefault(c[0], []).append(c)
    n_pairs = n_eval = 0
    for ca in range(len(classes)):
        for cb in range(ca, len(classes)):
            if ca == cb and len(classes[ca]) < 2:
                continue
            ta = classes[ca][0]
            tb = classes[cb][1] if ca == cb else classes[cb][0]
            for (x, A, mA, _) in by.get(ca, []):
                for (y, B, mB, _) in by.get(cb, []):
                    if ca == cb and A >= B:
                        continue
                    if len(A) < 2 and len(B) < 2:
                        continue                      # どちらにも次の飛行がなければ, 交換で得はない
                    base = max(mA, mB)
                    if base > UB + slack:
                        continue                      # 交換しても上限に届きそうにない組は見ない
                    sA, sB = sens(A), sens(B)
                    if sA & sB:
                        continue
                    SA, SB = _seq(I, ev, ta.tid, A), _seq(I, ev, tb.tid, B)
                    best = None
                    for i in range(len(SA)):
                        for j in range(len(SB)):
                            for lr in lands:
                                n_eval += 1
                                r = pair_schedule(I, ta, SA, tb, SB, (i, j), land=lr)
                                if r and (best is None or r[1] < best[0]):
                                    best = (r[1], (i, j, lr))
                    if best and best[0] <= UB + 1e-9 and best[0] < base - 1e-6:   # 交換で縮み, 上限以内になる組だけ
                        use = {ca: 2} if ca == cb else {ca: 1, cb: 1}
                        cols.append(dict(use=use, flights=[(ca, SA), (cb, SB)], sensors=sA | sB, m=best[0], swap=best[1]))
                        n_pairs += 1
                if time.time() - t0 > time_limit:
                    break
    if log:
        log(dict(一台の列=sum(1 for c in cols if c["swap"] is None), 二台の列=n_pairs, 交換の計算=n_eval, 秒=round(time.time() - t0, 1)))
    return cols, classes


def _partition_milp(I, cols, classes, T, J):
    from scipy.optimize import milp, LinearConstraint, Bounds
    import scipy.sparse as sp
    idx = [k for k, c in enumerate(cols) if c["m"] <= T + 1e-9]
    if not idx:
        return None
    jpos = {j: r for r, j in enumerate(J)}
    r, cc = [], []
    for col, k in enumerate(idx):
        for j in cols[k]["sensors"]:
            r.append(jpos[j]); cc.append(col)
    A_cov = sp.csr_matrix(([1] * len(r), (r, cc)), shape=(len(J), len(idx)))
    r2, c2, v2 = [], [], []
    for col, k in enumerate(idx):
        for b, u in cols[k]["use"].items():
            r2.append(b); c2.append(col); v2.append(u)
    A_cls = sp.csr_matrix((v2, (r2, c2)), shape=(len(classes), len(idx)))
    res = milp(np.zeros(len(idx)), constraints=[LinearConstraint(A_cov, 1, 1), LinearConstraint(A_cls, 0, [len(g) for g in classes])],
               integrality=np.ones(len(idx)), bounds=Bounds(0, 1), options=dict(time_limit=60, disp=False))
    if res.x is None or res.status != 0:
        return None
    return [idx[c] for c in np.nonzero(np.rint(res.x))[0]]


def build_partition_qubo(I, cols, classes, T, J, eps_total=0.3):
    """1 台の列と 2 台ぶんの列から選ぶ集合分割 QUBO.
        E = Σ_j (Σ_{c∋j} x_c − 1)²  +  Σ_b (Σ_c 使う台数_{c,b} x_c + スラック − 台数_b)²  +  ε Σ m_c x_c / Σ m
       2 台ぶんの列は, 拠点の台数の式で 2 台ぶん（同じ拠点なら係数 2）数える."""
    from exact import _slack_bits
    idx = [k for k, c in enumerate(cols) if c["m"] <= T + 1e-9]
    nX = len(idx)
    jpos = {j: r for r, j in enumerate(J)}
    cover = [[] for _ in J]
    for col, k in enumerate(idx):
        for j in cols[k]["sensors"]:
            cover[jpos[j]].append(col)
    if any(not c for c in cover):
        return None
    groups, nv = [], nX
    for b, g in enumerate(classes):
        mem = [(col, cols[k]["use"][b]) for col, k in enumerate(idx) if b in cols[k]["use"]]
        if not mem:
            continue
        w = _slack_bits(len(g))
        sl = list(range(nv, nv + len(w))); nv += len(w)
        groups.append(([c for c, _ in mem] + sl, [float(u) for _, u in mem] + [float(x) for x in w], float(len(g))))
    lin = np.zeros(nv); Q = np.zeros((nv, nv))
    for mem in cover:
        for a in mem:
            lin[a] -= 1.0
        for x in range(len(mem)):
            for y in range(x + 1, len(mem)):
                Q[mem[x], mem[y]] += 2.0
    for mem, co, rhs in groups:
        for x in range(len(mem)):
            lin[mem[x]] += co[x] * co[x] - 2.0 * rhs * co[x]
            for y in range(x + 1, len(mem)):
                Q[min(mem[x], mem[y]), max(mem[x], mem[y])] += 2.0 * co[x] * co[y]
    m = np.array([cols[k]["m"] for k in idx])
    lin[:nX] += eps_total * m / max(m.sum(), 1e-9)
    return dict(lin=lin, Q=Q, idx=idx, nX=nX, n=nv)


def solve_with_transfers(I, UB, method="milp", budget=60.0, seed=0, slack=15.0, log=None, cols=None):
    """乗り換え（2 台の交換）を許して, 完了時刻を最小化. method = "milp"（最適を証明）/ "qubo"（焼きなまし）/ "amplify".
    戻り値: (完了時刻, 選んだ列, info)"""
    from qubo_amplify import solve_inner
    t0 = time.time()
    J = list(I.recoverable)
    if cols is None:
        cols, classes = build_columns(I, UB, slack=slack, log=log)
    else:
        cols, classes = cols
    vals = sorted({c["m"] for c in cols})
    lo, hi = 0, len(vals) - 1
    best, hist = None, []
    while lo <= hi and time.time() - t0 < budget:
        mid = (lo + hi) // 2
        T = vals[mid]
        if method == "milp":
            ch = _partition_milp(I, cols, classes, T, J)
        else:
            mdl = build_partition_qubo(I, cols, classes, T, J)
            ch = None
            if mdl is not None:
                sols, _ = solve_inner(mdl["lin"], mdl["Q"], "neal" if method == "qubo" else "amplify", None, 3000, 16, 2000,
                                      (seed * 7919 + mid) % (1 << 31))
                for s in sols:
                    pick = [mdl["idx"][c] for c in np.nonzero(np.rint(s[:mdl["nX"]]))[0]]
                    cnt = {}
                    for k in pick:
                        for j in cols[k]["sensors"]:
                            cnt[j] = cnt.get(j, 0) + 1
                    use = {}
                    for k in pick:
                        for b, u in cols[k]["use"].items():
                            use[b] = use.get(b, 0) + u
                    if all(cnt.get(j, 0) == 1 for j in J) and all(use.get(b, 0) <= len(g) for b, g in enumerate(classes)):
                        ch = pick
                        break
        hist.append(dict(T=round(T, 2), 判定="あり" if ch is not None else "見つからず"))
        if ch is not None:
            got = max(cols[k]["m"] for k in ch)
            if best is None or got < best[0]:
                best = (got, ch)
            hi = int(np.searchsorted(vals, got - 1e-9)) - 1
        else:
            lo = mid + 1
    return (None if best is None else best[0]), (None if best is None else [cols[k] for k in best[1]]), \
        dict(history=hist, 列=len(cols), 二台の列=sum(1 for c in cols if c["swap"] is not None), 秒=round(time.time() - t0, 2))
