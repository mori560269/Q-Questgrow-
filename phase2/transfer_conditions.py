"""
phase2/transfer_conditions.py : 条件を変えて, 乗り換え（2 台の機体交換）が効く場面を探す

  変える条件: 最大飛行時間, ドローンの速さ, 充電の時間, 車の台数（各拠点の台数を倍）
  各条件で, 乗り換えなし（厳密解法）と 乗り換えあり（2 台ぶんの列 + 集合分割 MILP）の最適な完了時刻を比べる.
  乗り換えのモデル（transfer.py）は 1 回 1 基の飛行を前提にしているので, 比べる両方とも 1 基の飛行だけにそろえる.

  python transfer_conditions.py  → results/transfer_conditions.json
"""
import copy, itertools, json, os, sys, time
from multiprocessing import Pool

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "placement"))
OUT = os.path.join(HERE, "..", "results", "transfer_conditions.json")

FLIGHT = (15, 25, 35)
SPEED = (40, 60)
CHARGE = (30, 10)
FLEET = (1, 2)            # 各拠点の台数を何倍にするか


def task(arg):
    fl, spd, ch, fx = arg
    import real
    real.MAX_PER_FLIGHT = 1                       # 1 回 1 基の飛行だけ（乗り換えのモデルの前提にそろえる）
    from real import RealWorld, RealInstance, load_sample
    from cases import normalize_scenario
    from exact import solve_exact
    from equal_time import ils
    import transfer as T
    rw = RealWorld()
    sc = normalize_scenario(load_sample(), rw)
    sc = copy.deepcopy(sc)
    sc["drone"]["max_flight_time_min"] = fl
    sc["drone"]["cruise_speed_kmh"] = spd
    sc["dock"]["charge_time_min"] = ch
    for b in sc["drone_bases"]:
        b["num_vehicles"] *= fx
    I = RealInstance(rw, sc)
    out = dict(最大飛行_分=fl, 速さ_kmh=spd, 充電_分=ch, 台数=len(I.trucks), 届く距離_km=round(I.R1 / 1000, 2),
               回復可能=len(I.recoverable))
    t0 = time.time()
    st = ils(I, 3.0, 0)
    p, info = solve_exact(I, start=st, time_limit=90)
    e = I.evaluate(p)
    out["乗り換えなし"] = round(e["makespan"], 3)
    out["乗り換えなし_最適"] = bool(info.get("optimal"))
    UB = e["makespan"]
    cols = T.build_columns(I, UB, time_limit=90)
    out["二台の列"] = sum(1 for c in cols[0] if c["swap"] is not None)
    m, ch_, inf = T.solve_with_transfers(I, UB, "milp", cols=cols, budget=90)
    out["乗り換えあり"] = None if m is None else round(m, 3)
    out["交換を使った"] = sum(1 for c in (ch_ or []) if c["swap"] is not None)
    if m is not None:
        out["短縮_pct"] = round((UB - m) / UB * 100, 2)
    out["秒"] = round(time.time() - t0, 1)
    return out


def main():
    grid = list(itertools.product(FLIGHT, SPEED, CHARGE, FLEET))
    with Pool(4) as pool:
        res = list(pool.imap_unordered(task, grid))
    res.sort(key=lambda r: (r["最大飛行_分"], r["速さ_kmh"], -r["充電_分"], r["台数"]))
    for r in res:
        print(r, flush=True)
    json.dump(res, open(OUT, "w"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
