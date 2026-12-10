"""
phase2/transfer_cases.py : 乗り換え（2 台の機体交換）を車どうしのやり取りまで入れて, 34 問で解く（MILP と QUBO）
  python transfer_cases.py  → results/transfer_cases.json
"""
import glob, json, os, sys, time
from multiprocessing import Pool

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "placement"))
CASES = os.path.join(HERE, "..", "data", "phase2_cases")
OUT = os.path.join(HERE, "..", "results", "transfer_cases.json")


def task(path):
    from real import RealWorld, RealInstance
    from cases import load_case
    from equal_time import ils
    import transfer as T
    rw = RealWorld()
    sc = load_case(path, rw)
    I = RealInstance(rw, sc)
    out = dict(ケース=sc["scenario_id"], 回復可能=len(I.recoverable), 車=len(I.trucks))
    if not I.recoverable or any(len(f["sensors"]) > 1 for f in I.flights):
        out["省略"] = "回る対象がない, または 2 基を回る飛行がある"
        return out
    st = ils(I, 5.0, 0)
    e = I.evaluate(st)
    if e["recovered"] < len(I.recoverable):
        out["省略"] = "全基は回れない"
        return out
    UB = e["makespan"]
    t = time.time()
    cols = T.build_columns(I, UB, time_limit=90)
    out["列の数え上げ_秒"] = round(time.time() - t, 1)
    out["二台の列"] = sum(1 for c in cols[0] if c["swap"] is not None)
    m, ch, info = T.solve_with_transfers(I, UB, "milp", cols=cols)
    out["MILP_乗り換えあり"] = None if m is None else round(m, 3)
    out["交換を使った"] = sum(1 for c in (ch or []) if c["swap"] is not None)
    q = []
    for sd in (0, 1, 2):
        mq, chq, iq = T.solve_with_transfers(I, UB, "qubo", seed=sd, cols=cols, budget=60)
        q.append(None if mq is None else round(mq, 3))
    out["QUBO_乗り換えあり"] = q
    return out


def main():
    files = sorted(f for f in glob.glob(os.path.join(CASES, "*.json")) if not f.endswith("expected.json"))
    E = json.load(open(os.path.join(CASES, "expected.json")))
    with Pool(3) as pool:
        res = list(pool.imap_unordered(task, files))
    res.sort(key=lambda r: list(E).index(r["ケース"]))
    for r in res:
        ex = E[r["ケース"]]
        r["乗り換えなしの最良"] = dict(完了時刻=ex["完了時刻"], 最適=ex["最適を証明"])
        print(r, flush=True)
    json.dump(res, open(OUT, "w"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
