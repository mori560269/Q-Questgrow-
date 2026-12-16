"""
phase2/cases_summary.py : テストケース 34 問（data/phase2_cases/）の中身を, 企業さんに渡せる形にまとめる

  出力（results/）
    phase2_cases_summary.xlsx
      一覧          問題ごとの件数（通信断・回復可能・対応不能・通行止め・拠点・車・予備バッテリー）と, 配布サンプルから変えた条件
      通信断センサー  問題ごとの通信断センサー（ID・市町村・座標）
      通行止め区間    問題ごとの通行止め区間（ID・道路種別・構造・名称・市町村・中点の座標・長さ）
      拠点          問題ごとの拠点と車の台数（座標つき）
      説明          作り方と座標系
    phase2_cases_maps.png  34 問の地図（通信断センサー・通行止め区間・拠点）

  座標は配布データと同じ座標系（+proj=aeqd +lat_0=0 +lon_0=0 +datum=WGS84 +units=m）の x, y [m]
"""
import json
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "placement"))
from real import RealWorld, FAMILIES  # noqa: E402

ROOT = os.path.join(HERE, "..")
CASE_DIR = os.path.join(ROOT, "data", "phase2_cases")
OUT = os.path.join(ROOT, "results")

FAMILY_NOTE = {
    "S": "課題で配布されたサンプルそのもの",
    "A": "配布サンプルと同程度の地震（震源 1 つ）",
    "B": "大地震（被害範囲・通行止めが多い）",
    "C": "震源 2 つの複合災害。どこか 1 拠点の車が半分。予備バッテリー 0〜2 個",
    "D": "広域災害（被害範囲が広い）",
    "E_連続": "連続大地震（震源 2 つ・大規模）",
    "E": "境界の確認用（条件を 1 つだけ極端にした問題など）",
}


def family_of(cid):
    if cid.startswith("S"):
        return "S"
    if cid.startswith("E_連続"):
        return "E_連続"
    if cid[0] == "E" and cid[1].isdigit():
        return "E"
    return cid[0]


def flat(d, prefix=""):
    out = {}
    for k, v in d.items():
        if isinstance(v, dict):
            out.update(flat(v, prefix + k + "."))
        else:
            out[prefix + k] = v
    return out


def main():
    rw = RealWorld()
    files = sorted(f for f in os.listdir(CASE_DIR) if f.endswith(".json") and f != "expected.json")
    files.sort(key=lambda f: (0 if f.startswith("S") else 1, f))
    expected = json.load(open(os.path.join(CASE_DIR, "expected.json")))
    sample = json.load(open(os.path.join(CASE_DIR, "S00_配布サンプル.json")))
    sample_par = flat({k: sample[k] for k in ("fleet", "drone", "dock", "vehicle")})
    node_xy = {nid: rw.nodes[i] for i, nid in enumerate(rw.node_ids)}
    sensor_xy = dict(zip(rw.sensor_ids, rw.sensor_xy))
    sensor_muni = dict(zip(rw.sensor_ids, rw.sensor_muni))
    seg = dict(zip(rw.seg_ids, rw.seg))

    rows, sens_rows, seg_rows, base_rows, cases = [], [], [], [], []
    for f in files:
        sc = json.load(open(os.path.join(CASE_DIR, f)))
        cid = f[:-5]
        ex = expected.get(cid, {})
        down = [s if isinstance(s, str) else s["candidate_id"] for s in sc.get("disconnected_sensors", [])]
        closed = [str(s) for s in sc.get("closed_segments", [])]
        par = flat({k: sc[k] for k in ("fleet", "drone", "dock", "vehicle") if k in sc})
        diff = [f"{k}: {sample_par.get(k)} → {v}" for k, v in par.items()
                if k in sample_par and sample_par[k] != v]
        bases = sc["drone_bases"]
        L = sum(seg[s]["L"] for s in closed) / 1000.0
        n_struct = sum(seg[s]["structure"] != "none" for s in closed)
        n_mw = sum(seg[s]["hw"].startswith("motorway") for s in closed)
        rows.append(dict(
            問題=cid, 系統=FAMILY_NOTE[family_of(cid)], 題=sc.get("title", ""), 説明=sc.get("description", ""),
            通信断センサー=len(down), 回復可能=ex.get("回復可能"), 対応不能=len(ex.get("対応不能", [])),
            全基回復が可能=("はい" if ex.get("全基回復が可能") else "いいえ（時間内に回り切れない）"),
            通行止め区間=len(closed), 通行止めの総延長_km=round(L, 1), うち橋トンネル=n_struct, うち高速道路=n_mw,
            拠点=len(bases), 車の台数=sum(int(b.get("num_vehicles", b.get("vehicles", 1))) for b in bases),
            予備バッテリー=sc.get("fleet", {}).get("total_spare_batteries"),
            配布サンプルから変えた条件="、".join(diff) if diff else "なし"))
        for s in down:
            x, y = sensor_xy[s]
            reason = ex.get("対応不能の理由", {}).get(s, "")
            sens_rows.append(dict(問題=cid, センサーID=s, 市町村=sensor_muni[s], x_m=round(float(x), 1),
                                  y_m=round(float(y), 1), 対応不能の理由=reason))
        for s in closed:
            g = np.array(seg[s]["geom"], float)
            mx, my = g.mean(0)
            seg_rows.append(dict(問題=cid, 区間ID=s, 道路種別=seg[s]["hw"], 構造=seg[s]["structure"],
                                 名称=seg[s]["name"] or "", 市町村=seg[s]["muni"], 中点x_m=round(float(mx), 1),
                                 中点y_m=round(float(my), 1), 長さ_m=round(seg[s]["L"], 1)))
        for b in bases:
            x, y = node_xy[b["node_id"]]
            base_rows.append(dict(問題=cid, 拠点ID=b.get("facility_id", ""), ノードID=b["node_id"],
                                  名称=b.get("name", ""), 車の台数=int(b.get("num_vehicles", b.get("vehicles", 1))),
                                  x_m=round(float(x), 1), y_m=round(float(y), 1)))
        cases.append((cid, down, closed, bases))

    write_xlsx(rows, sens_rows, seg_rows, base_rows)
    draw_maps(rw, cases, node_xy, sensor_xy, seg)
    print(len(rows), "問", len(sens_rows), "センサー行", len(seg_rows), "区間行")


def write_xlsx(rows, sens_rows, seg_rows, base_rows):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    wb = Workbook()
    head_fill = PatternFill("solid", fgColor="E8F0F8")

    def sheet(ws, recs, widths=None):
        keys = list(recs[0].keys())
        ws.append(keys)
        for c in ws[1]:
            c.font = Font(bold=True)
            c.fill = head_fill
        for r in recs:
            ws.append([r[k] for k in keys])
        ws.freeze_panes = "B2"
        for i, k in enumerate(keys):
            col = ws.cell(row=1, column=i + 1).column_letter
            w = (widths or {}).get(k) or min(60, max(8, max(len(str(r[k])) for r in recs + [{k: k}]) * 1.6))
            ws.column_dimensions[col].width = w
        ws.auto_filter.ref = ws.dimensions

    ws = wb.active
    ws.title = "一覧"
    sheet(ws, rows, {"説明": 60, "配布サンプルから変えた条件": 60, "系統": 40})
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical="top")
    sheet(wb.create_sheet("通信断センサー"), sens_rows)
    sheet(wb.create_sheet("通行止め区間"), seg_rows)
    sheet(wb.create_sheet("拠点"), base_rows)
    ws = wb.create_sheet("説明")
    notes = [
        "テストケース 34 問の中身",
        "",
        "作ったもの：配布された Phase 2 の実データ（道路網・道路ノード・センサー候補地・配布サンプル）をもとに, こちらで作ったテスト用の災害シナリオです。",
        "目的：配布サンプル 1 問だけでなく, 規模や条件の違う問題で解き方を比べるため。ドック間の飛行のためのものではありません（基本の仕様＝離陸した車に戻る, で作っています）。",
        "",
        "内訳：配布サンプル 1 問 ＋ 系統 A〜D・連続大地震 各 4 問（20 問） ＋ 境界の確認用 13 問 ＝ 34 問",
        "  A 同等：震源 1 つ, 半径 20 km 以内のセンサーが確率 0.92 で通信断, 通行止め 平均 34 区間（配布サンプルの傾向に合わせた）",
        "  B 大地震：半径 30 km, 通行止め 平均 80 区間, 高速道路が閉じやすい",
        "  C 複合：震源 2 つ（半径 18 km）, どこか 1 拠点の車が半分, 予備バッテリー 0〜2 個",
        "  D 広域：半径 42 km, 通行止め 平均 130 区間",
        "  連続大地震：震源 2 つ（半径 32 km）, 通行止め 震源あたり平均 90 区間",
        "  境界の確認用（E01〜E13）：通信断 0 基, 全基対応不能, 拠点の孤立, 高速道路の全面通行止め, 全県被災, 低速, 長時間飛行 など, 条件を 1 つ極端にした問題",
        "通行止めの選び方：区間の中点が震源に近いほど, また橋・トンネルほど閉じやすい（確率 ∝ exp(−(距離/12 km)²) × 橋・トンネルなら 3.5）。配布サンプルの傾向に合わせた。",
        "",
        "座標系：配布データと同じ（+proj=aeqd +lat_0=0 +lon_0=0 +datum=WGS84 +units=m）。x, y の単位は m。",
        "回復可能：通行止めのため離陸地点に行けないセンサーを除いた数。対応不能の理由は「通信断センサー」シートにあります。",
        "全基回復が可能：いいえ の問題は, 時間内（ドックの充電回数の範囲）にすべては回り切れない問題です。",
        "ファイル：data/phase2_cases/*.json（配布形式とチームのアプリの形式のキーを両方持つ）",
    ]
    for n in notes:
        ws.append([n])
    ws.column_dimensions["A"].width = 140
    path = os.path.join(OUT, "phase2_cases_summary.xlsx")
    wb.save(path)
    print("wrote", path)


def draw_maps(rw, cases, node_xy, sensor_xy, seg):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import font_manager
    for name in ("Noto Sans CJK JP", "IPAexGothic", "WenQuanYi Zen Hei"):
        if any(name in f.name for f in font_manager.fontManager.ttflist):
            plt.rcParams["font.family"] = name
            break
    n = len(cases)
    cols = 6
    rows = (n + cols - 1) // cols
    fig, axes = plt.subplots(rows, cols, figsize=(cols * 4, rows * 4))
    allseg = [np.array(s["geom"], float) for s in rw.seg]
    for ax, (cid, down, closed, bases) in zip(axes.ravel(), cases):
        for g in allseg:
            ax.plot(g[:, 0], g[:, 1], color="#D0D5DA", lw=0.5, zorder=1)
        for s in closed:
            g = np.array(seg[s]["geom"], float)
            ax.plot(g[:, 0], g[:, 1], color="#D62728", lw=2.2, zorder=3)
        sx = rw.sensor_xy
        ax.scatter(sx[:, 0], sx[:, 1], s=6, color="#8A949C", zorder=2)
        if down:
            d = np.array([sensor_xy[s] for s in down])
            ax.scatter(d[:, 0], d[:, 1], s=22, color="#F47230", edgecolor="k", lw=0.3, zorder=4)
        b = np.array([node_xy[x["node_id"]] for x in bases])
        ax.scatter(b[:, 0], b[:, 1], s=60, marker="s", color="#1C6EB4", zorder=5)
        ax.set_title(f"{cid}\n通信断 {len(down)} 基・通行止め {len(closed)} 区間", fontsize=9)
        ax.set_aspect("equal")
        ax.set_xticks([]); ax.set_yticks([])
    for ax in axes.ravel()[n:]:
        ax.axis("off")
    from matplotlib.lines import Line2D
    fig.legend(handles=[Line2D([], [], color="#D62728", lw=2.2, label="通行止め区間"),
                        Line2D([], [], marker="o", ls="", color="#F47230", label="通信断センサー"),
                        Line2D([], [], marker="o", ls="", color="#8A949C", label="通信できるセンサー"),
                        Line2D([], [], marker="s", ls="", color="#1C6EB4", label="拠点")],
               loc="lower right", fontsize=12)
    fig.tight_layout()
    path = os.path.join(OUT, "phase2_cases_maps.png")
    fig.savefig(path, dpi=110)
    print("wrote", path)


if __name__ == "__main__":
    main()
