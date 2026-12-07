"""
phase2/solve_case.py : 任意のテストケース（災害シナリオ JSON）を解く

  使い方
    python solve_case.py ケース.json                         # 既定の手法で解き, 表を出す
    python solve_case.py ケース.json --methods exact,ils,qubo --budget 30
    python solve_case.py ../data/phase2_cases/               # フォルダ内の全ケース（expected.json があれば正解と比べる）
    AMPLIFY_TOKEN=... python solve_case.py ケース.json --methods exact,amplify

  ケースの形式: 配布形式（disconnected_sensors・drone_bases[].num_vehicles）でも, 渡辺さんのアプリの形式
  （comm_down_sensors・drone_bases[].vehicles）でもよい. 書いていない条件は配布サンプルの値になる（cases.normalize_scenario）.
  シナリオの drone / dock / vehicle / fleet の値（飛行時間・速さ・滞空・通信半径・往復距離・充電・準備・予備）はすべて計算に使う.

  手法（--methods, カンマ区切り）
    greedy   貪欲法 + 局所探索                  ils      反復局所探索
    exact    厳密解法（列挙 + 集合分割 MILP, 最適を証明）
    lns      LNS（部分問題を列の MILP）          qubo     列の集合分割 QUBO（CPU の焼きなまし, 列をまとめる）
    vrp      配送計画問題（一般化 VRP）として OR-Tools で解く（vrp.py）
    slot     時間枠の判定 QUBO（焼きなまし）     lnsqubo  LNS（部分問題を列の QUBO）
    amplify  列の集合分割 QUBO を Amplify AE で（環境変数 AMPLIFY_TOKEN が必要）

  出力: --out フォルダ（既定 results/cases/<scenario_id>/）に result.json（各手法の結果と最良の計画の予定表）,
        map.png（地図）, gantt.png（車ごとの行動）. フォルダを渡したときは summary.csv も書く.
"""
import argparse
import csv
import glob
import json
import os
import sys
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "placement"))
from real import RealWorld, RealInstance
from cases import load_case

ROOT = os.path.join(HERE, "..")
DEFAULT = "exact,ils,qubo"


def run_method(name, I, budget, seed=0, token=None):
    import solvers as S
    from equal_time import ils, qubo_bisect_timed
    from exact import solve_exact, solve_column_qubo
    from lns import lns
    if name == "greedy":
        return S.solve_greedy_ls(I, min(budget, 1.0))[0], {}
    if name == "ils":
        return ils(I, budget, seed), {}
    if name == "exact":
        return solve_exact(I, start=ils(I, min(5.0, budget * 0.2), seed), time_limit=budget)
    if name == "vrp":
        from vrp import solve_vrp
        return solve_vrp(I, budget, seed)
    if name == "lns":
        return lns(I, budget, seed, "colmilp", k_trucks=4), {}
    if name == "lnsqubo":
        return lns(I, budget, seed, "colqubo", k_trucks=4), {}
    if name == "slot":
        return qubo_bisect_timed(I, budget, seed), {}
    if name in ("qubo", "amplify"):
        st = S.local_search(I, S.greedy(I), 1.0)
        kw = dict(backend="amplify", token=token, ae_ms=3000) if name == "amplify" else {}
        p, info = solve_column_qubo(I, budget, seed, start=st, reduce=True, **kw)
        return p, dict(history=info.get("history"))
    raise ValueError(f"知らない手法: {name}")


LABEL = dict(greedy="貪欲法 + 局所探索", ils="反復局所探索", exact="厳密解法", lns="LNS（MILP）", qubo="列の集合分割 QUBO（焼きなまし）",
             slot="時間枠の判定 QUBO", lnsqubo="LNS（QUBO）", amplify="列の集合分割 QUBO（Amplify AE）",
             vrp="配送計画（OR-Tools, 一般化 VRP）")


def solve_case(sc, methods=DEFAULT, budget=30.0, out=None, rw=None, token=None, draw=True, quiet=False):
    rw = rw or RealWorld()
    I = RealInstance(rw, sc)
    say = (lambda *a: None) if quiet else print
    head = dict(scenario_id=sc["scenario_id"], 題=sc.get("title"), 通信断=len(I.targets), 回復可能=len(I.recoverable),
                対応不能=[I.target_ids[j] for j in I.unreachable], 対応不能の理由=I.unreach_reason, 車=len(I.trucks),
                予備バッテリー=I.spares_left, 飛行の候補=len(I.flights),
                二基以上を回る飛行=sum(len(f["sensors"]) > 1 for f in I.flights),
                届く距離_m=round(I.R1), 条件={k: round(v, 3) if isinstance(v, float) else v for k, v in I.P.items()})
    lb = I.lower_bound() if I.recoverable else 0.0
    head["下界"] = None if not np.isfinite(lb) else round(lb, 3)
    head["全基回復が可能"] = bool(np.isfinite(lb))
    say(f'[{sc["scenario_id"]}] 通信断 {head["通信断"]} / 回復可能 {head["回復可能"]} / 対応不能 {len(head["対応不能"])} / 車 {head["車"]} / '
        f'予備 {head["予備バッテリー"]} / 下界 {head["下界"]}')
    rows, best = [], None
    if not I.recoverable:
        say("  回復できるセンサーがありません（何もしなくてよい）")
    for m in ([] if not I.recoverable else [x.strip() for x in methods.split(",") if x.strip()]):
        t = time.time()
        try:
            p, info = run_method(m, I, budget, token=token)
            err = None
        except Exception as ex:
            p, info, err = None, {}, repr(ex)[:200]
        sec = time.time() - t
        if p is None:
            rows.append(dict(手法=LABEL.get(m, m), 回復数=None, 完了時刻=None, 秒=round(sec, 1), 備考=err or "解が出ない"))
            say(f"  {LABEL.get(m, m):<24} 解なし {err or ''}")
            continue
        e = I.evaluate(p)
        rt = list(e["rec_time"].values())
        row = dict(手法=LABEL.get(m, m), 回復数=e["recovered"], 完了時刻=round(e["makespan"], 2) if e["feasible"] else None,
                   平均回復時刻=round(float(np.mean(rt)), 2) if rt else None, 実行可能=e["feasible"],
                   予備を使う=e["spares_used"], 最適を証明=bool(info.get("optimal")) if m == "exact" else None,
                   秒=round(sec, 1), 備考=None)
        rows.append(row)
        say(f'  {LABEL.get(m, m):<24} 回復 {row["回復数"]} / 完了 {row["完了時刻"]} 分 / 平均 {row["平均回復時刻"]} 分 / {row["秒"]} 秒'
            + (" / 最適を証明" if row["最適を証明"] else ""))
        key = (-e["recovered"], 0 if e["feasible"] else 1, e["makespan"])
        if best is None or key < best[0]:
            best = (key, p, m)
    res = dict(**head, 結果=rows)
    if best is not None:
        from real_run import schedule_detail
        p = best[1]
        detail = schedule_detail(I, p)
        e = I.evaluate(p)
        res["最良の手法"] = LABEL.get(best[2], best[2])
        res["最良の計画"] = dict(完了時刻=round(e["makespan"], 3),
                              回復時刻={rw.sensor_ids[k]: round(v, 2) for k, v in sorted(e["rec_time"].items(), key=lambda kv: kv[1])},
                              車ごと=[dict(d, 行動=[{k: (round(v, 2) if isinstance(v, float) else v) for k, v in a.items()} for a in d["行動"]])
                                    for d in detail])
    if out:
        os.makedirs(out, exist_ok=True)
        json.dump(res, open(os.path.join(out, "result.json"), "w"), ensure_ascii=False, indent=1)
        if draw and best is not None:
            from real_run import draw as draw_fig
            draw_fig(rw, I, best[1], detail, os.path.join(out, "map.png"), os.path.join(out, "gantt.png"))
    return res


def main():
    ap = argparse.ArgumentParser(description="任意のテストケース（災害シナリオ JSON）を解く")
    ap.add_argument("path", help="ケースの JSON ファイル, またはケースの入ったフォルダ")
    ap.add_argument("--methods", default=DEFAULT, help=f"手法（カンマ区切り, 既定 {DEFAULT}）: greedy,ils,exact,lns,qubo,slot,lnsqubo,amplify,vrp")
    ap.add_argument("--budget", type=float, default=30.0, help="1 手法あたりの計算時間 [秒]（既定 30）")
    ap.add_argument("--out", default=None, help="出力フォルダ（既定 results/cases/<scenario_id>）")
    ap.add_argument("--no-figures", action="store_true", help="地図と行動の図を作らない")
    a = ap.parse_args()
    token = os.environ.get("AMPLIFY_TOKEN")
    if "amplify" in a.methods and not token:
        sys.exit("amplify を使うには環境変数 AMPLIFY_TOKEN に Amplify AE のトークンを入れてください")
    rw = RealWorld()
    if os.path.isdir(a.path):
        files = sorted(f for f in glob.glob(os.path.join(a.path, "*.json")) if os.path.basename(f) != "expected.json")
        exp_path = os.path.join(a.path, "expected.json")
        expected = json.load(open(exp_path)) if os.path.exists(exp_path) else {}
        base_out = a.out or os.path.join(ROOT, "results", "cases")
        summary = []
        for f in files:
            sc = load_case(f, rw)
            res = solve_case(sc, a.methods, a.budget, os.path.join(base_out, sc["scenario_id"]), rw, token, not a.no_figures)
            ex = expected.get(sc["scenario_id"], {})
            for r in res["結果"]:
                gap = None
                if r["完了時刻"] is not None and ex.get("完了時刻") and r["回復数"] == ex.get("回復数"):
                    gap = round((r["完了時刻"] - ex["完了時刻"]) / ex["完了時刻"] * 100, 2)
                summary.append(dict(ケース=sc["scenario_id"], 回復可能=res["回復可能"], 手法=r["手法"], 回復数=r["回復数"],
                                    完了時刻=r["完了時刻"], 正解の回復数=ex.get("回復数"), 正解の完了時刻=ex.get("完了時刻"),
                                    正解との差_pct=gap, 秒=r["秒"]))
        with open(os.path.join(base_out, "summary.csv"), "w", newline="") as fp:
            w = csv.DictWriter(fp, fieldnames=list(summary[0].keys()) if summary else ["ケース"])
            w.writeheader(); w.writerows(summary)
        print("まとめ:", os.path.join(base_out, "summary.csv"))
    else:
        sc = load_case(a.path, rw)
        out = a.out or os.path.join(ROOT, "results", "cases", sc["scenario_id"])
        solve_case(sc, a.methods, a.budget, out, rw, token, not a.no_figures)
        print("結果:", out)


if __name__ == "__main__":
    main()
