"""
phase2/transfer_bound.py : ドック間の飛行（別の車への着陸）を許すと, 完了時刻がどこまで縮みうるかの上限を見積もる

  乗り換えを許しても, 離陸地点 → センサー → 着陸地点 の経路はセンサーまでの最短距離の 2 倍以上なので, 届く範囲は変わらない.
  縮むのは「待ち」だけ. そこで理想的に乗り換えが働いた場合を 2 段階の緩和として, 厳密解法で最適値を求める.
    緩和 1: 充電待ちなし・飛行回数の上限なし（いつでも充電済みのドローンが手元にある）
    緩和 2: 緩和 1 ＋ 車はドローンの戻りを待たない（ドローンは別の車に降りる）
    緩和 3: 車はドローンの戻りを待たないが, 次に飛ばすには自分のドックで 30 分の充電が要る（1 台に 1 機・充電はドック, という
            条件では, 次のドローンは別の車から降りてきたものを充電して使うため）. 別の車のドローンが離陸直後に降りてくると楽観的に仮定
  本物の乗り換え（ドックの数・受け取る車がその場にいること・ドローンの台数を守る）の効果は, 必ず緩和 2 以下.
  1 台 1 機・ドックで充電という条件なら, 緩和 3 が現実に近い上限.

  python transfer_bound.py   → results/transfer_bound.json
"""
import copy, glob, json, os, sys, time
from multiprocessing import Pool
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "placement"))
CASES = os.path.join(HERE, "..", "data", "phase2_cases")
OUT = os.path.join(HERE, "..", "results", "transfer_bound.json")


def solve(rw, sc, no_wait, time_limit=60.0):
    from real import RealInstance
    from exact import solve_exact
    from equal_time import ils
    I = RealInstance(rw, sc)
    I.no_wait = no_wait
    if not I.recoverable:
        return None
    p, info = solve_exact(I, start=ils(I, 3.0, 0), time_limit=time_limit)
    e = I.evaluate(p)
    return dict(回復数=e["recovered"], 完了時刻=round(e["makespan"], 3), 最適=bool(info.get("optimal")))


def task(path):
    from real import RealWorld
    from cases import load_case
    rw = RealWorld()
    sc = load_case(path, rw)
    r1 = copy.deepcopy(sc)
    r1["dock"]["charge_time_min"] = 0
    r1["dock"]["internal_charges"] = 99
    out = dict(ケース=sc["scenario_id"])
    t = time.time()
    out["緩和1_充電待ちなし"] = solve(rw, r1, False)
    out["緩和2_戻りも待たない"] = solve(rw, r1, True)
    out["緩和3_戻り待ちなし_充電あり"] = solve(rw, sc, True)
    out["秒"] = round(time.time() - t, 1)
    return out


def main():
    files = sorted(f for f in glob.glob(os.path.join(CASES, "*.json")) if not f.endswith("expected.json"))
    E = json.load(open(os.path.join(CASES, "expected.json")))
    with Pool(4) as pool:
        res = list(pool.imap_unordered(task, files))
    res.sort(key=lambda r: list(E).index(r["ケース"]))
    for r in res:
        ex = E[r["ケース"]]
        r["今の最良（乗り換えなし）"] = dict(回復数=ex["回復数"], 完了時刻=ex["完了時刻"], 最適=ex["最適を証明"])
        for k in ("緩和1_充電待ちなし", "緩和2_戻りも待たない", "緩和3_戻り待ちなし_充電あり"):
            v = r[k]
            if v and ex["完了時刻"] > 0 and v["回復数"] == ex["回復数"]:
                v["短縮_pct"] = round((ex["完了時刻"] - v["完了時刻"]) / ex["完了時刻"] * 100, 1)
        print(r, flush=True)
    json.dump(res, open(OUT, "w"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
