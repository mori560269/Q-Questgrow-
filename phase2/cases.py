"""
phase2/cases.py : テストケース（災害シナリオ）の読み込み・検証と, テストケースの生成

  読み込み（load_case / normalize_scenario）
    配布形式（disconnected_sensors・drone_bases[].num_vehicles）と, 渡辺さんのアプリの形式
    （comm_down_sensors・drone_bases[].vehicles）のどちらでも読める. 書かれていない条件（ドローン・ドック・車の速さ・
    予備バッテリー）は配布サンプルの値で埋める. 存在しないセンサー・区間・ノードがあれば, どれかを示してエラーにする.

  生成（python cases.py）→ data/phase2_cases/
    ・系統 A〜E（real.make_real_scenario, サンプルと同等〜より複雑）× 4 問
    ・境界のケース 13 問（通信断 0 基, 全基対応不能, 拠点の孤立, 予備バッテリーが必要, 回り切れない, 高速道路の全面通行止め,
      全県被災, 低速, 通信半径 500 m, 長時間飛行のドローン, 充電が短い, 車が多い など）
    ・配布サンプル
    書き出すファイルは配布形式と渡辺さんのアプリの形式のキーを両方持つので, どちらのプログラムでも読める.
    expected.json に厳密解法の答え（回復可能数・対応不能・最適な完了時刻・下界）を書く（正解つきのテストケース）.
"""
import copy
import json
import os
import sys
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "placement"))
from real import RealWorld, RealInstance, load_sample, make_real_scenario, FAMILIES

ROOT = os.path.join(HERE, "..")
CASE_DIR = os.path.join(ROOT, "data", "phase2_cases")


# ---------------------------------------------------------------------- 読み込み・検証
def _first(d, *keys, default=None):
    for k in keys:
        if k in d and d[k] is not None:
            return d[k]
    return default


def normalize_scenario(d, rw, base=None):
    """どちらの形式のシナリオも, 配布形式（+ 渡辺さんのアプリのキー）にそろえる"""
    base = base or load_sample()
    sc = copy.deepcopy(d)
    down = _first(d, "disconnected_sensors", "comm_down_sensors", "down_sensors", "failed_sensors", "comm_down", default=[])
    down = [s if isinstance(s, str) else s["candidate_id"] for s in down]
    closed = [str(s) for s in _first(d, "closed_segments", "blocked_segments", "closures", default=[])]
    bases = []
    for i, b in enumerate(_first(d, "drone_bases", default=base["drone_bases"])):
        nv = int(_first(b, "num_vehicles", "vehicles", "dock_vehicles", default=1))
        bases.append(dict(facility_id=b.get("facility_id", f"B{i + 1}"), node_id=b["node_id"],
                          name=b.get("name", b["node_id"]), num_vehicles=nv, vehicles=nv))
    for key in ("fleet", "drone", "dock", "vehicle"):
        merged = copy.deepcopy(base[key])
        merged.update(d.get(key, {}))
        sc[key] = merged
    sc["vehicle"]["speed_kmh"] = {**base["vehicle"]["speed_kmh"], **d.get("vehicle", {}).get("speed_kmh", {})}
    # 検証
    err = []
    bad = sorted(set(down) - set(rw.sensor_ids))
    if bad:
        err.append(f"存在しないセンサー: {bad[:10]}")
    bad = sorted(set(closed) - set(rw.seg_ids))
    if bad:
        err.append(f"存在しない道路区間: {bad[:10]}")
    bad = [b["node_id"] for b in bases if b["node_id"] not in rw.nid]
    if bad:
        err.append(f"存在しない拠点ノード: {bad}")
    if len(set(down)) != len(down):
        err.append("通信断センサーに重複があります")
    if sum(b["num_vehicles"] for b in bases) == 0:
        err.append("車が 1 台もありません")
    if err:
        raise ValueError(" / ".join(err))
    sc["scenario_id"] = str(d.get("scenario_id", "case"))
    sc["title"] = d.get("title", sc.get("description", sc["scenario_id"]))
    sc["disconnected_sensors"] = down
    sc["comm_down_sensors"] = list(down)                 # 渡辺さんのアプリのキー
    sc["closed_segments"] = sorted(set(closed))
    sc["drone_bases"] = bases
    return sc


def load_case(path, rw=None):
    rw = rw or RealWorld()
    return normalize_scenario(json.load(open(path)), rw)


# ---------------------------------------------------------------------- 生成
def _segs_within(rw, pts, radius):
    """どこかの点が pts のどれかから radius 以内にある道路区間"""
    out = []
    for sid, s in zip(rw.seg_ids, rw.seg):
        g = np.array(s["geom"])
        d = np.min(np.hypot(g[:, None, 0] - pts[None, :, 0], g[:, None, 1] - pts[None, :, 1]))
        if d <= radius:
            out.append(sid)
    return out


def edge_cases(rw):
    smp = load_sample()
    S = {s: i for i, s in enumerate(rw.sensor_ids)}
    kencho = rw.nodes[rw.nid["N00164"]]
    near_k = sorted(rw.sensor_ids, key=lambda s: np.hypot(*(rw.sensor_xy[S[s]] - kencho)))
    cases = []

    def mk(cid, title, **kw):
        c = copy.deepcopy(smp)
        c["scenario_id"] = cid
        c["title"] = title
        c["description"] = title
        for k, v in kw.items():
            if k in ("drone", "dock", "fleet", "vehicle"):
                c[k].update(v)
            else:
                c[k] = v
        cases.append(c)

    mk("E01_最小", "通信断 1 基（県庁の近く）, 通行止めなし", disconnected_sensors=near_k[:1], closed_segments=[])
    mk("E02_通信断なし", "通信断 0 基（何もしなくてよい）", disconnected_sensors=[], closed_segments=[])
    grp = [s for s in rw.sensor_ids if s.startswith("P07_")][:5]
    pts = rw.sensor_xy[[S[s] for s in grp]]
    mk("E03_全基対応不能", "東南村の 5 基が通信断, その周り 5.5 km の道路がすべて通行止め（全基が対応不能になるはず）",
       disconnected_sensors=grp, closed_segments=_segs_within(rw, pts, 5500))
    adj = [sid for sid, s in zip(rw.seg_ids, rw.seg) if rw.nid["N00407"] in (s["a"], s["b"])]
    mk("E04_拠点の孤立", "配布サンプル + 北東町役場につながる道路がすべて通行止め（北東の 2 台は動けない）",
       closed_segments=sorted(set(smp["closed_segments"]) | set(adj)))
    one = [dict(b, num_vehicles=(1 if b["node_id"] == "N00164" else 0)) for b in smp["drone_bases"]]
    mk("E05_予備バッテリーが必要", "車は県庁の 1 台だけ, 県庁の近くの 7 基が通信断（予備を使えば 9 回まで飛べる）",
       drone_bases=one, disconnected_sensors=near_k[:7], closed_segments=[], fleet=dict(total_spare_batteries=1))
    mk("E06_回り切れない", "E05 と同じで予備バッテリーなし（5 回しか飛べず, 2 基は回れない）",
       drone_bases=one, disconnected_sensors=near_k[:7], closed_segments=[], fleet=dict(total_spare_batteries=0))
    mw = [sid for sid, s in zip(rw.seg_ids, rw.seg) if s["hw"].startswith("motorway")]
    mk("E07_高速道路の全面通行止め", "配布サンプル + 高速道路（ランプを含む）がすべて通行止め",
       closed_segments=sorted(set(smp["closed_segments"]) | set(mw)))
    a = make_real_scenario(rw, "A_同等", 7)
    mk("E08_全県被災", "86 基すべてが通信断（車と充電回数が足りず, 全部は回れない）, 通行止めは A 系統の 1 問と同じ",
       disconnected_sensors=list(rw.sensor_ids), closed_segments=a["closed_segments"], fleet=dict(total_spare_batteries=2))
    mk("E09_低速", "配布サンプル + 車の速さがすべて半分（大雨・渋滞）",
       vehicle=dict(speed_kmh={k: v / 2 for k, v in smp["vehicle"]["speed_kmh"].items()}))
    mk("E10_通信半径500m", "配布サンプル + ドローンの通信半径 500 m（センサーの真上まで行かなくてよい）",
       drone=dict(comm_radius_m=500))
    mk("E11_長時間飛行", "配布サンプル + 最大飛行 35 分のドローン（届く距離は往復 20 km の上限で 10 km に抑えられる. 2 基を回る飛行も出る）",
       drone=dict(max_flight_time_min=35))
    mk("E12_充電と準備が短い", "配布サンプル + 充電 15 分, 離陸準備 0 分",
       dock=dict(charge_time_min=15), vehicle=dict(launch_setup_time_min=0))
    b = make_real_scenario(rw, "B_大地震", 2)
    many = [dict(x, num_vehicles=x["num_vehicles"] * 2) for x in smp["drone_bases"]]
    mk("E13_車が多い", "B 系統の 1 問 + 車が倍（16 台）", disconnected_sensors=b["disconnected_sensors"],
       closed_segments=b["closed_segments"], drone_bases=many)
    return cases


def all_cases(rw, per_family=4):
    out = [dict(load_sample(), scenario_id="S00_配布サンプル", title="配布サンプル（東南村西部を震源とする地震）")]
    for fam in FAMILIES:
        for sd in range(per_family):
            c = make_real_scenario(rw, fam, sd)
            c["scenario_id"] = f"{fam}_{sd}"
            c["title"] = c["description"]
            out.append(c)
    return out + edge_cases(rw)


def answer(rw, sc, time_limit=120.0):
    """厳密解法による答え（正解）"""
    from equal_time import ils
    from exact import solve_exact
    I = RealInstance(rw, sc)
    t0 = time.time()
    lb = I.lower_bound() if I.recoverable else 0.0
    cap = None
    if I.recoverable:
        import solvers as S
        from lns import lns
        st = ils(I, 5.0, 0)
        p, info = solve_exact(I, start=st, time_limit=time_limit)
        e = I.evaluate(p)
        if not info.get("optimal"):
            # 最適を証明できなかったときは, LNS（部分問題を厳密解法で）で 60 秒さらに詰める
            q = lns(I, 60.0, 0, "colmilp", k_trucks=4, start=p)
            eq = I.evaluate(q)
            if (-eq["recovered"], eq["makespan"]) < (-e["recovered"], e["makespan"]):
                p, e = q, eq
        if all(len(f["sensors"]) == 1 for f in I.flights):
            cap = I.evaluate(S.coverage_start(I))["recovered"]      # 台数と充電回数から決まる回復数の上限（最大流）
    else:
        info, e = dict(optimal=True), dict(recovered=0, makespan=0.0, rec_time={})
    rt = list(e["rec_time"].values())
    return dict(通信断=len(I.targets), 回復可能=len(I.recoverable), 対応不能=[I.target_ids[j] for j in I.unreachable],
                対応不能の理由=I.unreach_reason, 回復数=e["recovered"], 回復数の上限=cap, 完了時刻=round(e["makespan"], 3),
                平均回復時刻=round(float(np.mean(rt)), 3) if rt else None,
                最適を証明=bool(info.get("optimal")) and e["recovered"] == len(I.recoverable),
                下界=None if not np.isfinite(lb) else round(lb, 3), 全基回復が可能=bool(np.isfinite(lb)),
                二基以上を回る飛行=sum(len(f["sensors"]) > 1 for f in I.flights), 秒=round(time.time() - t0, 1))


def main():
    rw = RealWorld()
    os.makedirs(CASE_DIR, exist_ok=True)
    cases = all_cases(rw)
    exp_path = os.path.join(CASE_DIR, "expected.json")
    expected = json.load(open(exp_path)) if os.path.exists(exp_path) else {}
    for c in cases:
        sc = normalize_scenario(c, rw)
        json.dump(sc, open(os.path.join(CASE_DIR, f"{sc['scenario_id']}.json"), "w"), ensure_ascii=False, indent=1)
        if sc["scenario_id"] not in expected or not expected[sc["scenario_id"]].get("最適を証明") \
                or "回復数の上限" not in expected[sc["scenario_id"]]:
            expected[sc["scenario_id"]] = dict(題=sc["title"], **answer(rw, sc))
            json.dump(expected, open(exp_path, "w"), ensure_ascii=False, indent=1)
        r = expected[sc["scenario_id"]]
        print(sc["scenario_id"], r["通信断"], r["回復可能"], r["回復数"], r["完了時刻"], r["最適を証明"], r["秒"], flush=True)


if __name__ == "__main__":
    main()
