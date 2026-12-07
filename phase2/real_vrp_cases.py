"""
phase2/real_vrp_cases.py : 配送計画（OR-Tools, 一般化 VRP）を, 34 問のテストケースで正解（expected.json）と比べる
  同じ計算時間（30 秒）で, OR-Tools と 反復局所探索 を解き, 回復数・完了時刻・正解との差を記録する
  python real_vrp_cases.py  → results/real_vrp_cases.json
"""
import glob, json, os, sys, time
from multiprocessing import Pool
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "placement"))
CASES = os.path.join(HERE, "..", "data", "phase2_cases")
OUT = os.path.join(HERE, "..", "results", "real_vrp_cases.json")
BUDGET = 30.0


def task(path):
    from real import RealWorld, RealInstance
    from cases import load_case
    from vrp import solve_vrp
    from equal_time import ils
    rw = RealWorld()
    sc = load_case(path, rw)
    I = RealInstance(rw, sc)
    out = dict(ケース=sc["scenario_id"], 回復可能=len(I.recoverable),
               二基以上を回る飛行=sum(len(f["sensors"]) > 1 for f in I.flights))
    if not I.recoverable:
        return out
    for name, fn in (("OR-Tools", lambda: solve_vrp(I, BUDGET, 0)[0]), ("反復局所探索", lambda: ils(I, BUDGET, 0))):
        t = time.time(); p = fn(); sec = time.time() - t
        e = I.evaluate(p)
        out[name] = dict(回復数=e["recovered"], 完了時刻=round(e["makespan"], 3) if e["feasible"] else None, 秒=round(sec, 1))
    return out


def main():
    files = sorted(f for f in glob.glob(os.path.join(CASES, "*.json")) if not f.endswith("expected.json"))
    with Pool(4) as pool:
        res = list(pool.imap_unordered(task, files))
    E = json.load(open(os.path.join(CASES, "expected.json")))
    res.sort(key=lambda r: list(E).index(r["ケース"]))
    for r in res:
        ex = E[r["ケース"]]
        r["正解"] = dict(回復数=ex["回復数"], 完了時刻=ex["完了時刻"], 最適を証明=ex["最適を証明"])
        for m in ("OR-Tools", "反復局所探索"):
            if m in r and r[m]["完了時刻"] is not None and r[m]["回復数"] == ex["回復数"] and ex["完了時刻"] > 0:
                r[m]["正解との差_pct"] = round((r[m]["完了時刻"] - ex["完了時刻"]) / ex["完了時刻"] * 100, 2)
        print(r, flush=True)
    json.dump(res, open(OUT, "w"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
