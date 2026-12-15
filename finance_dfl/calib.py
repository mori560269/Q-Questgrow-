"""温度の合っていないサンプラーで DFL が成り立つかを、原因ごとに切り分ける実験。

実験 A（温度だけを変える）:
    厳密なボルツマン分布 p_T(x) ∝ exp(f(x; r̂)/T) を全列挙（C(20,5)=15,504）で計算し、
    T = m·T0（m = 0.25, 0.5, 0.75, 1, 1.5, 2, 4）で比べる。サンプラーの不完全さは入らない。
    最適化手法の影響を分けるため、Adam と SGD の両方で学習する
    （Adam は勾配の大きさを座標ごとに正規化するので、温度のずれを吸収している可能性がある）。

実験 B（サンプラーを変える。名目温度は T0）:
    exact       厳密な期待値
    exact32     厳密な分布から独立に 32 個引いた平均（有限サンプルのばらつきだけを入れる）
    sa_<sw>     焼きなまし 32 回、掃引 sw 回（偏り＋ばらつき）
    perturb     摂動法（Berthet ら）。参考
    Amplify AE はこの環境から接続できないため、別途 Colab で同じ指標を出す。

指標（基準はすべて exact T0）:
    勾配は 2 段階で測る。
      g_r  = E[x] − x*                    （予測 r̂ に対する勾配。事例ごと）
      g_θ  = 1/n Σ g_r ⊗ [z, 1]           （モデルの重み W, b に対する勾配。ヤコビアンを通した後）
    cos_r, cos_theta   基準とのコサイン類似度（cos_r は事例ごとの平均）
    relerr_theta       ‖g_θ − g_θ(T0)‖ / ‖g_θ(T0)‖
    mean_err           銘柄ごとの選択確率の誤差 |E[x] − E_T0[x]| の平均
    regret             その条件で最後まで学習したときのテストの正規化後悔
    勾配は 2 つの点で測る: MSE で学習したモデル（学習の出発点に近い）と、
    exact T0 で 5 エポックだけ DFL 学習したモデル（学習の途中）。
B ではさらに、サンプラーの平均に最も近い厳密分布の温度（実効温度 T_eff）と、
その T_eff での平均の誤差（分布の再現精度）を出す。
"""
import json
import os
import time

import numpy as np

from finance_dfl.dfl import (Problem, SASampler, fit_mse, make_data, perturb_mean, predict,
                             regret)

MULTS = (0.25, 0.5, 0.75, 1.0, 1.5, 2.0, 4.0)


def fit(P, z, r, mean_fn, epochs=40, lr=0.05, batch=20, seed=0, opt="adam"):
    """dfl.fit_dfl と同じ。ただし最適化手法を選べる。初期値 0、バッチ順は seed で固定。"""
    rng = np.random.default_rng(seed)
    n, p = z.shape
    N = r.shape[1]
    x_star = P.argmax(r)
    w, b = np.zeros((N, p)), np.zeros(N)
    mw, vw, mb, vb, t = np.zeros_like(w), np.zeros_like(w), np.zeros_like(b), np.zeros_like(b), 0
    for _ in range(epochs):
        idx = rng.permutation(n)
        for s in range(0, n, batch):
            bi = idx[s:s + batch]
            g_r = mean_fn(predict(w, b, z[bi])) - x_star[bi]
            gw = g_r.T @ z[bi] / len(bi)
            gb = g_r.mean(0)
            if opt == "sgd":
                w -= lr * gw
                b -= lr * gb
                continue
            t += 1
            mw = 0.9 * mw + 0.1 * gw; vw = 0.999 * vw + 0.001 * gw**2
            mb = 0.9 * mb + 0.1 * gb; vb = 0.999 * vb + 0.001 * gb**2
            c1, c2 = 1 - 0.9**t, 1 - 0.999**t
            w -= lr * (mw / c1) / (np.sqrt(vw / c2) + 1e-8)
            b -= lr * (mb / c1) / (np.sqrt(vb / c2) + 1e-8)
    return w, b


def exact_iid_mean(P, r, T, m, rng):
    """厳密なボルツマン分布から独立に m 個引いた平均。"""
    s = P.scores(r) / T
    s -= s.max(1, keepdims=True)
    w = np.exp(s)
    w /= w.sum(1, keepdims=True)
    out = np.zeros_like(r)
    for k in range(r.shape[0]):
        out[k] = P.X[rng.choice(len(w[k]), size=m, p=w[k])].mean(0)
    return out


def grad_metrics(E, E0, x_star, z):
    """E, E0: (n, N) 期待値。基準 E0 に対する勾配の一致度。"""
    g, g0 = E - x_star, E0 - x_star
    nr = np.linalg.norm(g, axis=1) * np.linalg.norm(g0, axis=1)
    ok = nr > 1e-12
    cos_r = float(np.mean(np.sum(g * g0, 1)[ok] / nr[ok]))
    Z = np.concatenate([z, np.ones((len(z), 1))], 1)
    G, G0 = (g.T @ Z).ravel() / len(z), (g0.T @ Z).ravel() / len(z)
    return {"cos_r": cos_r,
            "cos_theta": float(G @ G0 / (np.linalg.norm(G) * np.linalg.norm(G0))),
            "relerr_theta": float(np.linalg.norm(G - G0) / np.linalg.norm(G0)),
            "norm_ratio": float(np.linalg.norm(G) / np.linalg.norm(G0)),
            "mean_err": float(np.mean(np.abs(E - E0)))}


def setup(deg, seed, N=20, K=5, p=5, n_train=200, n_test=500, gamma=0.5, noise=0.5):
    rng = np.random.default_rng(1000 * deg + seed)          # dfl.run と同じデータ
    B = rng.binomial(1, 0.5, size=(N, p)).astype(float)
    Fl = rng.normal(scale=0.3, size=(N, 2))
    Sigma = Fl @ Fl.T + 0.05 * np.eye(N)
    P = Problem(N, K, Sigma, gamma)
    ztr, rtr = make_data(n_train, N, p, deg, B, Fl, noise, rng)
    zte, rte = make_data(n_test, N, p, deg, B, Fl, noise, rng)
    return P, ztr, rtr, zte, rte


def run(degs=(6, 1), seeds=5, T0=0.1, epochs=40, sa_sweeps=(20, 200, 2000),
        sa_train=(20, 200), reads=32, log=print):
    rows = []
    Tgrid = T0 * np.geomspace(0.05, 20, 41)
    for deg in degs:
        for seed in range(seeds):
            t_start = time.time()
            P, ztr, rtr, zte, rte = setup(deg, seed)
            xs = P.argmax(rtr)
            w0, b0 = fit_mse(ztr, rtr)
            base = {"deg": deg, "seed": seed, "T0": T0,
                    "mse_regret": regret(P, rte, predict(w0, b0, zte))}
            # 勾配を測る 2 点
            # 学習途中の点（exact T0 で 5 エポック）。収束点だと T0 の勾配が 0 に近づき、
            # 基準との比が意味を持たなくなるため、途中で止める
            wd, bd = fit(P, ztr, rtr, lambda rh: P.gibbs_mean(rh, T0), 5, seed=seed)
            points = {"at_mse": predict(w0, b0, ztr), "at_dfl": predict(wd, bd, ztr)}
            E0 = {k: P.gibbs_mean(v, T0) for k, v in points.items()}

            # ---- 実験 A
            for m in MULTS:
                T = m * T0
                row = dict(base, exp="A", cond=f"exact_x{m}", T=T)
                for k, rh in points.items():
                    for name, val in grad_metrics(P.gibbs_mean(rh, T), E0[k], xs, ztr).items():
                        row[f"{k}_{name}"] = val
                for opt, lr in (("adam", 0.05), ("sgd", 0.05)):
                    w, b = fit(P, ztr, rtr, lambda rh: P.gibbs_mean(rh, T), epochs,
                               lr=lr, seed=seed, opt=opt)
                    row[f"regret_{opt}"] = regret(P, rte, predict(w, b, zte))
                rows.append(row)
                log(f"A deg={deg} seed={seed} T={m}T0  cosθ(mse)={row['at_mse_cos_theta']:.3f} "
                    f"cosθ(dfl)={row['at_dfl_cos_theta']:.3f} relerr(mse)={row['at_mse_relerr_theta']:.2f} "
                    f"regret adam={row['regret_adam']:.4f} sgd={row['regret_sgd']:.4f}")

            # ---- 実験 B
            samplers = {"exact": lambda rh, r=None: P.gibbs_mean(rh, T0)}
            erng = np.random.default_rng(seed + 77)
            samplers["exact32"] = lambda rh: exact_iid_mean(P, rh, T0, reads, erng)
            prng = np.random.default_rng(seed + 99)
            samplers["perturb"] = lambda rh: perturb_mean(P, rh, T0, reads, prng)
            sas = {}
            for sw in sa_sweeps:
                sas[sw] = SASampler(P, T0, reads=reads, sweeps=sw, seed=seed)
                samplers[f"sa_{sw}"] = sas[sw].mean
            for name, fn in samplers.items():
                row = dict(base, exp="B", cond=name, T=T0)
                for k, rh in points.items():
                    E = fn(rh)
                    for mname, val in grad_metrics(E, E0[k], xs, ztr).items():
                        row[f"{k}_{mname}"] = val
                    # 実効温度: 平均がいちばん近い厳密分布の温度
                    errs = [np.mean(np.abs(E - P.gibbs_mean(rh, T))) for T in Tgrid]
                    j = int(np.argmin(errs))
                    row[f"{k}_T_eff"] = float(Tgrid[j])
                    row[f"{k}_mean_err_at_Teff"] = float(errs[j])
                if name.startswith("sa_"):
                    row["feasible"] = float(np.mean(sas[int(name[3:])].feasible_rate))
                if name == "exact" or name in ("exact32", "perturb") or int(name.split("_")[1]) in sa_train:
                    w, b = fit(P, ztr, rtr, fn, epochs, seed=seed)
                    row["regret_adam"] = regret(P, rte, predict(w, b, zte))
                rows.append(row)
                log(f"B deg={deg} seed={seed} {name:8s} cosθ(mse)={row['at_mse_cos_theta']:.3f} "
                    f"cosθ(dfl)={row['at_dfl_cos_theta']:.3f} Teff/T0={row['at_mse_T_eff'] / T0:.2f} "
                    f"err@Teff={row['at_mse_mean_err_at_Teff']:.3f} "
                    f"regret={row.get('regret_adam', float('nan')):.4f}")
            log(f"-- deg={deg} seed={seed} done in {time.time() - t_start:.0f}s")
    return rows


def summarize(rows):
    lines = []
    keys = ["at_mse_cos_theta", "at_mse_relerr_theta", "at_mse_mean_err",
            "at_dfl_cos_theta", "at_dfl_relerr_theta", "regret_adam", "regret_sgd"]
    for deg in sorted({r["deg"] for r in rows}, reverse=True):
        lines.append(f"deg={deg}  mse_regret={np.mean([r['mse_regret'] for r in rows if r['deg'] == deg]):.4f}")
        lines.append("cond".ljust(14) + "".join(k.replace("at_", "")[:16].rjust(17) for k in keys))
        conds = list(dict.fromkeys(r["cond"] for r in rows if r["deg"] == deg))
        for c in conds:
            sub = [r for r in rows if r["deg"] == deg and r["cond"] == c]
            cells = []
            for k in keys:
                v = [r[k] for r in sub if k in r]
                cells.append((f"{np.mean(v):.4f}±{np.std(v):.4f}" if v else "-").rjust(17))
            lines.append(c.ljust(14) + "".join(cells))
    return "\n".join(lines)


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, default=5)
    ap.add_argument("--degs", type=str, default="6,1")
    ap.add_argument("--out", type=str, default="results/finance_dfl_calib.json")
    a = ap.parse_args()
    rows = run(degs=tuple(int(d) for d in a.degs.split(",")), seeds=a.seeds)
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    json.dump(rows, open(a.out, "w"), ensure_ascii=False, indent=1)
    print(summarize(rows))
