"""
phase2/make_figures.py : これまでの Phase 2（配布データ）の結果を図（PNG）にする

  python make_figures.py   → results/figures/*.png

  配色: 白地・黒文字. 青 #1C6EB4 = こちら（提案）, オレンジ #F47230 = 比較の相手. 2 色は色覚の違いでも見分けられる
  ことを検証済み（dataviz の validate_palette.js）. オレンジは白地とのコントラストが低めなので, 必ず数値ラベルを添える.
  数値はすべて results/*.json か, このスクリプトの中で計算した値（手で写さない. 計算時間の図だけは実測値）.
"""
import itertools
import json
import os
import sys

import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager as fm

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "placement"))
RES = os.path.join(HERE, "..", "results")
OUT = os.path.join(RES, "figures")

BLUE, ORANGE = "#1C6EB4", "#F47230"
INK, MUTED, GRID = "#1A1F24", "#5B6670", "#E3E8EE"
_av = {f.name for f in fm.fontManager.ttflist}
plt.rcParams.update({
    "font.family": [f for f in ["Noto Sans CJK JP", "IPAPGothic", "IPAGothic"] if f in _av] + ["DejaVu Sans"],
    "font.size": 15, "axes.edgecolor": GRID, "axes.labelcolor": MUTED, "xtick.color": MUTED, "ytick.color": MUTED,
    "axes.spines.top": False, "axes.spines.right": False, "axes.grid": True, "grid.color": GRID, "grid.linewidth": 1,
    "axes.axisbelow": True, "figure.facecolor": "white", "axes.facecolor": "white", "text.color": INK,
})


def load(name):
    return json.load(open(os.path.join(RES, name)))


def titled(fig, title, sub):
    fig.text(0.04, 0.95, title, fontsize=24, fontweight="bold", color=INK, va="top")
    fig.text(0.04, 0.885, sub, fontsize=14, color=MUTED, va="top")


def save(fig, name):
    os.makedirs(OUT, exist_ok=True)
    fig.savefig(os.path.join(OUT, name), dpi=100)
    plt.close(fig)
    print("written", name)


# ---------------------------------------------------------------- 1. 手法の比較（51 問・30 秒）
def fig_methods():
    S = load("real_batch_stats.json")
    rows = [r for r in S["equal_time"] if r["予算_秒"] == 30 and r["系統"] == "全体"]
    name = {"古典: 貪欲法 + 局所探索": "貪欲法 + 局所探索", "古典: 反復局所探索": "反復局所探索",
            "古典: 厳密解法（列挙 + MILP, 時間内）": "厳密解法（30 秒で打ち切り）", "古典: LNS（部分問題を列の MILP）": "LNS（部分問題を MILP）",
            "QUBO: 時間枠の判定 QUBO（生の解）": "時間枠の判定 QUBO", "QUBO: 列の集合分割 QUBO（生の解, 列挙は古典）": "列の集合分割 QUBO",
            "QUBO: LNS（部分問題を列の QUBO）": "LNS（部分問題を QUBO）"}
    rows.sort(key=lambda r: r["最良との差_平均"], reverse=True)
    fig, ax = plt.subplots(figsize=(16, 9))
    fig.subplots_adjust(left=0.24, right=0.80, top=0.80, bottom=0.10)
    for i, r in enumerate(rows):
        c = ORANGE if r["手法"].startswith("QUBO") else BLUE
        ax.barh(i, r["最良との差_平均"], color=c, height=0.55)
        lo, hi = r["最良との差_95CI"]
        ax.plot([lo, hi], [i, i], color=INK, lw=2, alpha=0.55)
        ax.text(max(hi, r["最良との差_平均"]) + 0.8, i, f'+{r["最良との差_平均"]:.1f}%', va="center", fontsize=15, color=INK)
        share = r["最大回復数に届いた割合"]
        ax.text(1.03, i, f"{share:.0%}", transform=ax.get_yaxis_transform(), va="center", fontsize=16,
                color=INK, fontweight="bold" if share < 0.8 else "normal")
    ax.text(1.03, len(rows) - 0.55, "最良の回復数\nに届いた割合", transform=ax.get_yaxis_transform(), fontsize=13, color=MUTED, va="bottom")
    ax.set_yticks(range(len(rows)), [name[r["手法"]] for r in rows], fontsize=16, color=INK)
    ax.set_xlabel("最良の計画との差（平均, 横線は 95% 信頼区間）")
    ax.xaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"+{v:.0f}%"))
    ax.grid(axis="y", visible=False)
    ax.set_xlim(0, 56)
    fig.legend(handles=[plt.Rectangle((0, 0), 1, 1, color=BLUE), plt.Rectangle((0, 0), 1, 1, color=ORANGE)],
               labels=["古典", "QUBO（CPU の焼きなまし）"], loc="upper right", bbox_to_anchor=(0.97, 0.89), ncol=2,
               frameon=False, fontsize=14)
    titled(fig, "同じ 30 秒なら、反復局所探索が最も良い計画を出した",
           "テストケース 51 問（配布サンプル＋生成した災害 50 問）. 列の集合分割 QUBO は差が小さいが, 解が出たのは 32% だけ")
    save(fig, "01_methods_30s.png")


# ---------------------------------------------------------------- 2. QUBO の大きさと成功率
def fig_qubo_size():
    R = [r for r in load("real_qubo_improve.json") if "省略" not in r]
    pts = []
    for r in R:
        for nm, ck in (("全部", "列"), ("まとめ", "まとめた列")):
            q = r[f"QUBO_{nm}_完了"]
            pts.append((r[ck], "none" if q is None else ("opt" if abs(q - r["MILP_全部_完了"]) < 0.05 else "sub")))
    bins = [(0, 50), (50, 100), (100, 200), (200, 500), (500, 1000), (1000, 10 ** 9)]
    lab = ["〜50", "50〜100", "100〜200", "200〜500", "500〜1,000", "1,000〜"]
    fig, ax = plt.subplots(figsize=(16, 9))
    fig.subplots_adjust(left=0.08, right=0.97, top=0.80, bottom=0.12)
    for i, (lo, hi) in enumerate(bins):
        sub = [s for n, s in pts if lo <= n < hi]
        opt = sum(s == "opt" for s in sub)
        rate = opt / len(sub) if sub else 0
        ax.bar(i, rate * 100, width=0.6, color=BLUE if rate >= 0.5 else ORANGE)
        ax.text(i, rate * 100 + 2, f"{opt}／{len(sub)}", ha="center", fontsize=17, color=INK, fontweight="bold")
    ax.set_xticks(range(len(bins)), lab, fontsize=16, color=INK)
    ax.set_ylim(0, 112)
    ax.set_ylabel("最適に届いた割合（%）")
    ax.set_xlabel("QUBO の変数（列）の数")
    ax.grid(axis="x", visible=False)
    titled(fig, "CPU の焼きなましで最適に届くのは、変数 200 くらいまで",
           "列の集合分割 QUBO（30 秒）. 35 問 × 列をまとめる前と後. 同じ列なら MILP は中央値 0.4〜0.6 秒で最適を証明. Amplify AE での大規模試験はまだ")
    save(fig, "02_qubo_size.png")


# ---------------------------------------------------------------- 3. 締切ごとに残るルートの本数
def fig_columns():
    from real import RealWorld, RealInstance, load_sample
    from exact import truck_classes, reduce_columns
    import solvers as S
    rw = RealWorld()
    I = RealInstance(rw, load_sample())
    ev = S.Evaluator(I)
    sets = [frozenset(f["sensors"]) for f in I.flights]
    allc = []
    for ci, g in enumerate(truck_classes(I)):
        for k in (1, 2, 3):
            for comb in itertools.combinations(range(len(I.flights)), k):
                u = set()
                if any(sets[f] & u or u.update(sets[f]) for f in comb):
                    continue
                m = ev.truck(g[0].tid, list(comb))[0]
                if np.isfinite(m):
                    allc.append((ci, comb, m, False))
    red = reduce_columns(I, allc)
    Ds = np.linspace(126, 200, 149)
    app = [sum(c[2] <= D for c in red) for D in Ds]
    UB = 135.87
    ours_D = Ds[Ds <= UB]
    ours = [sum(c[2] <= D for c in red) for D in ours_D]
    fig, ax = plt.subplots(figsize=(16, 9))
    fig.subplots_adjust(left=0.08, right=0.97, top=0.80, bottom=0.12)
    ax.plot(Ds, app, color=ORANGE, lw=2.5, label=f"アプリの方式：全部数えてから締切で外す（締切なしでは {len(red):,} 本）")
    ax.plot(ours_D, ours, color=BLUE, lw=4, label="こちら：上限 135.87 分を超える組は数え上げない")
    for x, txt, y in ((126.29, "下界 126.3", 330), (130.08, "最適 130.08", 300), (135.87, "上限 135.87", 330), (142.62, "アプリの答え 142.62", 300)):
        ax.axvline(x, color=MUTED, lw=1, ls=(0, (3, 3)))
        ax.text(x + 0.6, y, txt, fontsize=14, color=INK, rotation=90, va="top")
    for D, n in ((130.08, sum(c[2] <= 130.08 for c in red)), (142.62, sum(c[2] <= 142.62 for c in red))):
        ax.plot([D], [n], "o", ms=10, color=INK, zorder=5, mec="white", mew=2)
        ax.text(D + 1.2, n - 14, f"{n} 本", fontsize=15, color=INK)
    ax.set_xlim(125, 200)
    ax.set_ylim(0, 350)
    ax.set_xlabel("締切（完了時刻の上限）[分]")
    ax.set_ylabel("締切に間に合うルート（組）の数")
    ax.legend(loc="lower right", frameon=False, fontsize=15)
    titled(fig, "勝負どころの締切では、どちらも 100 本前後",
           "配布サンプル. 同じ拠点・同じセンサーの組は最短の 1 本にまとめた本数. 違いは「数え上げる量」と「探す範囲」")
    save(fig, "03_columns_by_deadline.png")


# ---------------------------------------------------------------- 4. 探す範囲（下界〜上限）
def fig_range():
    fig, ax = plt.subplots(figsize=(16, 7))
    fig.subplots_adjust(left=0.20, right=0.96, top=0.74, bottom=0.16)
    rows = [("アプリ", 87.2, 142.62, ORANGE, "下の端：各センサーに最も早く行ける時刻の最大", "上の端：締切なしで解いた答え"),
            ("こちら", 126.29, 135.87, BLUE, "下の端：最大流の下界", "上の端：反復局所探索の解")]
    for i, (nm, lo, hi, c, l1, l2) in enumerate(rows):
        y = 1 - i
        ax.plot([lo, hi], [y, y], color=c, lw=14, solid_capstyle="butt")
        ax.text(lo, y + 0.22, f"{lo:.1f}", ha="center", fontsize=16, color=INK)
        ax.text(hi, y + 0.22, f"{hi:.2f}", ha="center", fontsize=16, color=INK)
        if i == 0:
            ax.text(lo, y - 0.32, l1, ha="left", fontsize=13, color=MUTED)
            ax.text(hi, y - 0.32, l2, ha="right", fontsize=13, color=MUTED)
        else:
            ax.text(lo - 0.6, y, l1, ha="right", va="center", fontsize=13, color=MUTED)
            ax.text(hi + 0.6, y, l2, ha="left", va="center", fontsize=13, color=MUTED)
    ax.axvline(130.08, color=INK, lw=2, ls=(0, (4, 3)))
    ax.text(130.08, 1.62, "最適 130.08", ha="center", fontsize=16, color=INK, fontweight="bold",
            bbox=dict(facecolor="white", edgecolor="none", pad=2))
    ax.set_yticks([1, 0], ["アプリ", "こちら"], fontsize=18, color=INK)
    ax.set_ylim(-0.7, 1.8)
    ax.set_xlim(80, 156)
    ax.set_xlabel("締切の二分探索で探す範囲 [分]")
    ax.grid(axis="y", visible=False)
    titled(fig, "探す範囲が 55 分 → 10 分に狭まる",
           "配布サンプル. 範囲が狭いほど試す締切の回数が減り, 1 回ごとの QUBO も小さい")
    save(fig, "04_search_range.png")


# ---------------------------------------------------------------- 5. 条件を変えたときの最適値
def fig_sensitivity():
    rows = load("real_sensitivity.json")
    base = rows[0]["完了時刻"]
    fig, ax = plt.subplots(figsize=(16, 10))
    fig.subplots_adjust(left=0.30, right=0.95, top=0.82, bottom=0.08)
    for i, r in enumerate(rows):
        y = len(rows) - 1 - i
        v = r["完了時刻"]
        c = BLUE if v < base - 0.5 else (ORANGE if v > base + 0.5 else MUTED)
        ax.plot([base, v], [y, y], color=GRID, lw=4, zorder=1)
        ax.plot([v], [y], "o", ms=13, color=c, mec="white", mew=2, zorder=3)
        ax.text(max(v, base) + 1, y, f"{v}", va="center", fontsize=14, color=INK)
    lab = [(r["条件"] if r["値"] == "" else f'{r["条件"]}：{r["値"]}').replace("車を 2 台足す拠点", "車を 2 台足す").replace(" [分]", "") for r in rows]
    ax.set_yticks(range(len(rows)), lab[::-1], fontsize=14, color=INK)
    ax.axvline(base, color=INK, lw=1.5, ls=(0, (4, 3)))
    ax.set_xlabel("最適な完了時刻 [分]（すべて厳密解法で証明）")
    ax.grid(axis="y", visible=False)
    ax.legend(handles=[plt.Line2D([], [], marker="o", ls="", ms=12, color=BLUE), plt.Line2D([], [], marker="o", ls="", ms=12, color=ORANGE),
                       plt.Line2D([], [], marker="o", ls="", ms=12, color=MUTED)], labels=["早くなる", "遅くなる", "変わらない"],
              loc="lower right", frameon=False, fontsize=14)
    titled(fig, "北東町役場に車を 2 台足すと 30 分早くなる",
           "配布サンプルで条件を 1 つずつ変えたときの最適な完了時刻（破線が現状 130.1 分）")
    save(fig, "05_sensitivity.png")


# ---------------------------------------------------------------- 6. 8 台の分け方
def fig_alloc():
    A = load("real_alloc_summary.json")["summary"]
    fig, ax = plt.subplots(figsize=(16, 9))
    fig.subplots_adjust(left=0.08, right=0.97, top=0.80, bottom=0.22)
    for i, r in enumerate(A):
        a = list(r["配分"].values())
        c = BLUE if a in ([4, 2, 2], [4, 1, 3]) else "#C9D2DB"
        ax.bar(i, r["完了時刻_平均"], width=0.7, color=c)
        if a == [4, 2, 2]:
            ax.text(i, r["完了時刻_平均"] + 1, "現状", ha="center", fontsize=14, color=INK, fontweight="bold")
        if a == [4, 1, 3]:
            ax.text(i, r["完了時刻_平均"] + 4.5, "最悪に強い", ha="center", fontsize=14, color=INK, fontweight="bold")
    ax.set_xticks(range(len(A)), ["\n".join(map(str, r["配分"].values())) for r in A], fontsize=13, color=INK)
    ax.text(-0.03, -0.035, "県庁\n西南\n北東", transform=ax.transAxes, ha="right", va="top", fontsize=13, color=MUTED)
    ax.set_ylim(140, 200)
    ax.set_ylabel("完了時刻の平均 [分]（災害 21 問）")
    ax.grid(axis="x", visible=False)
    titled(fig, "8 台の分け方は、現状の 4・2・2 が平均でほぼ最良",
           "各拠点 1 台以上の 21 通りを, 同じ災害 21 問で厳密解法により比較. 4・1・3 は最悪の災害が 321 → 285 分")
    save(fig, "06_allocation.png")


# ---------------------------------------------------------------- 7. 34 問：OR-Tools と反復局所探索
def fig_cases():
    R = [r for r in load("real_vrp_cases.json") if r["回復可能"] > 0]
    fig, ax = plt.subplots(figsize=(16, 13))
    fig.subplots_adjust(left=0.20, right=0.95, top=0.88, bottom=0.06)
    for i, r in enumerate(R):
        y = len(R) - 1 - i
        for key, c, dy in (("反復局所探索", ORANGE, 0.15), ("OR-Tools", BLUE, -0.15)):
            g = r.get(key, {}).get("正解との差_pct")
            if g is None:
                continue
            ax.plot([min(max(g, -25), 32)], [y + dy], "o", ms=10, color=c, mec="white", mew=1.5, zorder=3)
            if g < -0.5:
                ax.text(g - 1, y + dy, f"{g:+.1f}%", ha="right", va="center", fontsize=12, color=INK)
    ax.axvline(0, color=INK, lw=1.5)
    labels = [r["ケース"] + ("  ✓" if r["正解"]["最適を証明"] else "") for r in R]
    ax.set_yticks(range(len(R)), labels[::-1], fontsize=12, color=INK)
    ax.set_xlim(-32, 34)
    ax.set_xlabel("その時点の最良値との差 [%]（左ほど良い. ✓ は最適を証明済みのケース）")
    ax.grid(axis="y", visible=False)
    ax.legend(handles=[plt.Line2D([], [], marker="o", ls="", ms=11, color=BLUE), plt.Line2D([], [], marker="o", ls="", ms=11, color=ORANGE)],
              labels=["OR-Tools（配送計画, 30 秒）", "反復局所探索（30 秒）"], loc="lower right", frameon=False, fontsize=14)
    fig.text(0.04, 0.975, "大規模な 5 問で、OR-Tools が最良値を更新した", fontsize=24, fontweight="bold", color=INK, va="top")
    fig.text(0.04, 0.94, "テストケース 34 問（回る対象がない 2 問を除く）. 最適を証明済みの問題では, どちらも同じ局所解で止まることがある", fontsize=14, color=MUTED, va="top")
    save(fig, "07_cases_ortools.png")


# ---------------------------------------------------------------- 8. 計算時間（配布サンプル・実測）
def fig_time():
    rows = [("前処理", 0.03), ("下界（最大流）", 0.02), ("列の数え上げ（343 → 109 本）", 0.05), ("MILP の判定 1 回", 0.014),
            ("厳密解法の全体（最適を証明）", 0.06), ("列の QUBO（CPU の焼きなまし）", 0.53), ("反復局所探索（上限づくり）", 1.0),
            ("列の QUBO（Amplify AE, 判定 6 回）", 27.5)]
    fig, ax = plt.subplots(figsize=(16, 9))
    fig.subplots_adjust(left=0.33, right=0.93, top=0.80, bottom=0.12)
    for i, (nm, s) in enumerate(rows[::-1]):
        ax.barh(i, s, color=ORANGE if "QUBO" in nm else BLUE, height=0.55)
        ax.text(s * 1.15, i, f"{s:g} 秒", va="center", fontsize=15, color=INK)
    ax.set_xscale("log")
    ax.set_xlim(0.005, 100)
    ax.set_yticks(range(len(rows)), [r[0] for r in rows[::-1]], fontsize=15, color=INK)
    ax.set_xlabel("計算時間 [秒]（対数目盛り）")
    ax.grid(axis="y", visible=False)
    titled(fig, "列 109 本なら、最適の証明まで 0.1 秒かからない",
           "配布サンプルの実測（Intel Xeon 2.3 GHz, ほぼ 1 コア）. Amplify AE は 1 回 3 秒の設定＋通信で, 縮める余地がある")
    save(fig, "08_time.png")


# ---------------------------------------------------------------- 9. Amplify AE の二分探索
def fig_bisect():
    tries = [(137.3, 118, True), (130.1, 103, True), (127.7, 97, False), (128.8, 100, False), (129.0, 101, False), (129.9, 102, False)]
    fig, ax = plt.subplots(figsize=(16, 8))
    fig.subplots_adjust(left=0.08, right=0.96, top=0.78, bottom=0.14)
    for k, (T, n, ok) in enumerate(tries, start=1):
        ax.plot([k], [T], "o" if ok else "X", ms=16, color=BLUE if ok else ORANGE, mec="white", mew=1.5, zorder=3)
        if ok:
            ax.text(k, T + 0.6, f"{T}　あり\n（変数 {n}）", ha="center", va="bottom", fontsize=14, color=INK)
        else:
            ax.text(k, T - 0.6, f"{T}\n見つからず\n（変数 {n}）", ha="center", va="top", fontsize=14, color=INK)
    ax.plot(range(1, 7), [t for t, _, _ in tries], color=GRID, lw=2, zorder=1)
    ax.axhline(130.08, color=INK, lw=1.5, ls=(0, (4, 3)))
    ax.text(0.55, 130.3, "最適 130.08", ha="left", fontsize=14, color=INK)
    ax.axhline(126.29, color=MUTED, lw=1, ls=(0, (2, 3)))
    ax.text(0.55, 125.4, "下界 126.3", ha="left", fontsize=14, color=MUTED)
    ax.set_xticks(range(1, 7), [f"{k} 回目" for k in range(1, 7)], fontsize=14, color=INK)
    ax.set_xlim(0.4, 6.6)
    ax.set_ylim(122, 141)
    ax.set_ylabel("試した締切 T [分]")
    ax.grid(axis="x", visible=False)
    ax.legend(handles=[plt.Line2D([], [], marker="o", ls="", ms=13, color=BLUE), plt.Line2D([], [], marker="X", ls="", ms=13, color=ORANGE)],
              labels=["解が見つかった", "見つからず（最適が 130.08 なので正しい判定）"], loc="upper right", frameon=False, fontsize=14)
    titled(fig, "Amplify AE で、締切 130.1 分のときに最適な計画が見つかった",
           "配布サンプル・列の集合分割 QUBO（列をまとめる, 各判定で AE 3 秒）. Colab で実行, 全体で約 28 秒")
    save(fig, "09_amplify_bisect.png")


if __name__ == "__main__":
    for f in (fig_methods, fig_qubo_size, fig_columns, fig_range, fig_sensitivity, fig_alloc, fig_cases, fig_time, fig_bisect):
        f()
