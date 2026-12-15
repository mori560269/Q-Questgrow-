"""決定重視学習（DFL）の最適化部分を QUBO にし、アニーリングのサンプルで勾配を作る試作。

問題（1 日ぶん）:
    N 銘柄から K 銘柄を選ぶ。x ∈ {0,1}^N, Σx = K
    最大化  f(x; r) = r·x − γ xᵀΣx      （r: リターン、Σ: リスク）
予測モデル:
    r̂ = W z + b   （z: その日の共通の特徴量 p 個。W は銘柄ごとの感応度 N×p）
    真のリターンは r_i = ((B_i·z)/√p + 3)^deg × ノイズ。deg が大きいほど線形モデルが外れる

学習のしかた（loss）:
    mse      普通の 2 段階。予測誤差を最小にしてから選ぶ
    gibbs    DFL。選び方をボルツマン分布 p(x) ∝ exp(f(x; r̂)/T) でぼかす
             （Fenchel-Young 損失）。勾配 = E_p[x] − x*（x* は真のリターンでの最適）
             N=20, K=5 は 15,504 通りなので、分布を厳密に計算できる（基準）
    perturb  DFL。r̂ にノイズを足して最適化し、その平均で E[x] を近似（Berthet ら）
    sa       DFL。E[x] を、QUBO を焼きなまし（neal）で解いたサンプルの平均で近似
             → Amplify AE などのアニーラに置き換えるのはこの部分
評価:
    正規化後悔 = Σ(f(x*; r) − f(x̂; r)) / Σ|f(x*; r)|   （x̂ は予測で選んだ銘柄）
"""
import itertools
import time

import numpy as np


# ---------------------------------------------------------------- データ
def make_data(n, N, p, deg, B, F, noise, rng):
    """Elmachtoub & Grigas（SPO）型の人工データ。B: (N, p) 銘柄ごとの感応度。"""
    z = rng.normal(size=(n, p))
    lin = z @ B.T / np.sqrt(p)                                 # (n, N)
    r = ((lin + 3.0) ** deg) / (3.5 ** deg)
    r *= rng.uniform(1 - noise, 1 + noise, size=r.shape)
    return z, r


class Problem:
    """K-of-N 選択。全組合せを列挙して、最適と厳密なボルツマン分布を出す。"""

    def __init__(self, N, K, Sigma, gamma):
        self.N, self.K, self.Sigma, self.gamma = N, K, Sigma, gamma
        combos = np.array(list(itertools.combinations(range(N), K)))
        X = np.zeros((len(combos), N))
        X[np.arange(len(combos))[:, None], combos] = 1.0
        self.X = X
        self.risk = gamma * np.einsum("ci,ij,cj->c", X, Sigma, X)  # (C,)

    def scores(self, r):                       # r: (n, N) → (n, C)
        return r @ self.X.T - self.risk

    def argmax(self, r):
        return self.X[np.argmax(self.scores(r), axis=1)]

    def value(self, x, r):                     # f(x; r)
        return np.sum(x * r, 1) - self.gamma * np.einsum("ni,ij,nj->n", x, self.Sigma, x)

    def gibbs_mean(self, r, T):
        s = self.scores(r) / T
        s -= s.max(1, keepdims=True)
        w = np.exp(s)
        w /= w.sum(1, keepdims=True)
        return w @ self.X

    def qubo(self, r, A):
        """最小化する形の QUBO: −r·x + γxᵀΣx + A(Σx − K)²（定数は落とす）"""
        Q = self.gamma * self.Sigma + A * np.ones((self.N, self.N))
        Q = Q.copy()
        diag = -r - 2 * A * self.K
        Q[np.diag_indices(self.N)] = self.gamma * np.diag(self.Sigma) + A + diag
        return Q


def regret(P, r_true, r_hat):
    x_star = P.argmax(r_true)
    x_hat = P.argmax(r_hat)
    v_star = P.value(x_star, r_true)
    v_hat = P.value(x_hat, r_true)
    return float(np.sum(v_star - v_hat) / np.sum(np.abs(v_star)))


# ---------------------------------------------------------------- E[x] の推定
class SASampler:
    """neal の焼きなまし。最後の温度を T にして、サンプルの平均を E[x] とする。"""

    def __init__(self, P, T, reads=32, sweeps=200, A=None, seed=0):
        import neal
        self.P, self.T, self.reads, self.sweeps = P, T, reads, sweeps
        self.A = A
        self.s = neal.SimulatedAnnealingSampler()
        self.rng = np.random.default_rng(seed)
        self.feasible_rate = []

    def mean(self, r):
        P = self.P
        out = np.zeros_like(r)
        for k in range(r.shape[0]):
            # 罰が強すぎると 1 ビットずつの反転が止まり、分布が凍る（試験で確認）。
            # リターンの幅に合わせて弱めに置き、満たさないサンプルは捨てる
            A = self.A if self.A is not None else 0.3 * np.ptp(r[k]) + 0.2
            # Σx = K の上では r を一律にずらしても順位は変わらない。
            # 中央値を引いて、1 個足す・抜く得を 0 付近にそろえると、弱い罰でも K 個に収まる
            Q = P.qubo(r[k] - np.median(r[k]), A)
            qd = {(i, j): (Q[i, j] if i == j else 2 * Q[i, j])
                  for i in range(P.N) for j in range(i, P.N) if Q[i, j] != 0}
            res = self.s.sample_qubo(qd, num_reads=self.reads, num_sweeps=self.sweeps,
                                     beta_range=(0.1 / self.T, 1.0 / self.T),
                                     seed=int(self.rng.integers(2**31)))
            S = res.record.sample.astype(float)
            ok = S.sum(1) == P.K
            self.feasible_rate.append(ok.mean())
            S = S[ok] if ok.any() else P.argmax(r[k:k + 1])
            out[k] = S.mean(0)
        return out


def perturb_mean(P, r, sigma, M, rng):
    acc = np.zeros_like(r)
    for _ in range(M):
        acc += P.argmax(r + sigma * rng.normal(size=r.shape))
    return acc / M


# ---------------------------------------------------------------- 学習
def predict(W, b, z):
    return z @ W.T + b


def fit_mse(z, r):
    n, p = z.shape
    Z = np.concatenate([z, np.ones((n, 1))], 1)
    coef, *_ = np.linalg.lstsq(Z, r, rcond=None)                # (p+1, N)
    return coef[:p].T.copy(), coef[p].copy()


def fit_dfl(P, z, r, mean_fn, epochs=40, lr=0.05, batch=20, rng=None, init=None):
    """Fenchel-Young 損失。勾配 dL/dr̂ = E_p[x] − x*。"""
    n, p = z.shape
    N = r.shape[1]
    x_star = P.argmax(r)
    w, b = (np.zeros((N, p)), np.zeros(N)) if init is None else (init[0].copy(), init[1].copy())
    mw, vw, mb, vb, t = np.zeros_like(w), np.zeros_like(w), np.zeros_like(b), np.zeros_like(b), 0
    for ep in range(epochs):
        idx = rng.permutation(n)
        for s in range(0, n, batch):
            bi = idx[s:s + batch]
            g_r = mean_fn(predict(w, b, z[bi])) - x_star[bi]          # (B, N)
            gw = g_r.T @ z[bi] / len(bi)                                # (N, p)
            gb = g_r.mean(0)
            t += 1                                                     # Adam
            mw = 0.9 * mw + 0.1 * gw; vw = 0.999 * vw + 0.001 * gw**2
            mb = 0.9 * mb + 0.1 * gb; vb = 0.999 * vb + 0.001 * gb**2
            c1, c2 = 1 - 0.9**t, 1 - 0.999**t
            w -= lr * (mw / c1) / (np.sqrt(vw / c2) + 1e-8)
            b -= lr * (mb / c1) / (np.sqrt(vb / c2) + 1e-8)
    return w, b


# ---------------------------------------------------------------- 実験
def run(N=20, K=5, p=5, n_train=200, n_test=500, degs=(1, 2, 4, 6), seeds=5,
        gamma=0.5, noise=0.5, T=0.1, sa_reads=32, epochs=40, log=print):
    rows = []
    for deg in degs:
        for seed in range(seeds):
            rng = np.random.default_rng(1000 * deg + seed)
            B = rng.binomial(1, 0.5, size=(N, p)).astype(float)
            Fl = rng.normal(scale=0.3, size=(N, 2))
            Sigma = Fl @ Fl.T + 0.05 * np.eye(N)
            P = Problem(N, K, Sigma, gamma)
            ztr, rtr = make_data(n_train, N, p, deg, B, Fl, noise, rng)
            zte, rte = make_data(n_test, N, p, deg, B, Fl, noise, rng)
            res = {"deg": deg, "seed": seed}

            t0 = time.time()
            w0, b0 = fit_mse(ztr, rtr)
            res["mse"] = regret(P, rte, predict(w0, b0, zte)); res["t_mse"] = time.time() - t0

            t0 = time.time()
            w, b = fit_dfl(P, ztr, rtr, lambda rh: P.gibbs_mean(rh, T), epochs, rng=rng)
            res["gibbs"] = regret(P, rte, predict(w, b, zte)); res["t_gibbs"] = time.time() - t0

            t0 = time.time()
            prng = np.random.default_rng(seed)
            w, b = fit_dfl(P, ztr, rtr, lambda rh: perturb_mean(P, rh, T, sa_reads, prng),
                           epochs, rng=rng)
            res["perturb"] = regret(P, rte, predict(w, b, zte)); res["t_perturb"] = time.time() - t0

            t0 = time.time()
            sa = SASampler(P, T, reads=sa_reads, seed=seed)
            w, b = fit_dfl(P, ztr, rtr, sa.mean, epochs, rng=rng)
            res["sa"] = regret(P, rte, predict(w, b, zte)); res["t_sa"] = time.time() - t0
            res["sa_feasible"] = float(np.mean(sa.feasible_rate))

            rows.append(res)
            log(f"deg={deg} seed={seed}  mse {res['mse']:.4f}  gibbs {res['gibbs']:.4f}  "
                f"perturb {res['perturb']:.4f}  sa {res['sa']:.4f}  "
                f"(sa feasible {res['sa_feasible']:.2f}, {res['t_sa']:.0f}s)")
    return rows


if __name__ == "__main__":
    import argparse
    import json
    import os
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, default=5)
    ap.add_argument("--degs", type=str, default="1,2,4,6")
    ap.add_argument("--epochs", type=int, default=40)
    ap.add_argument("--T", type=float, default=0.1)
    ap.add_argument("--out", type=str, default="results/finance_dfl.json")
    a = ap.parse_args()
    rows = run(degs=tuple(int(d) for d in a.degs.split(",")), seeds=a.seeds,
               epochs=a.epochs, T=a.T)
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    json.dump(rows, open(a.out, "w"), ensure_ascii=False, indent=1)
    for deg in sorted({r["deg"] for r in rows}):
        sub = [r for r in rows if r["deg"] == deg]
        print(f"deg={deg}: " + "  ".join(
            f"{m} {np.mean([r[m] for r in sub]):.4f}" for m in ["mse", "gibbs", "perturb", "sa"]))


def temperature_sweep(deg=6, seeds=3, Ts=(0.03, 0.1, 0.3, 1.0), sweeps_list=(20, 200, 2000),
                      N=20, K=5, p=5, n_train=200, n_test=500, gamma=0.5, noise=0.5,
                      epochs=40, log=print):
    """温度 T と、焼きなましの長さ（＝実効温度のずれ）を変えて、後悔がどれだけ動くか。"""
    rows = []
    for seed in range(seeds):
        rng = np.random.default_rng(1000 * deg + seed)
        B = rng.binomial(1, 0.5, size=(N, p)).astype(float)
        Fl = rng.normal(scale=0.3, size=(N, 2))
        Sigma = Fl @ Fl.T + 0.05 * np.eye(N)
        P = Problem(N, K, Sigma, gamma)
        ztr, rtr = make_data(n_train, N, p, deg, B, Fl, noise, rng)
        zte, rte = make_data(n_test, N, p, deg, B, Fl, noise, rng)
        w0, b0 = fit_mse(ztr, rtr)
        base = regret(P, rte, predict(w0, b0, zte))
        for T in Ts:
            r = {"seed": seed, "T": T, "mse": base}
            w, b = fit_dfl(P, ztr, rtr, lambda rh: P.gibbs_mean(rh, T), epochs,
                           rng=np.random.default_rng(seed))
            r["gibbs"] = regret(P, rte, predict(w, b, zte))
            for sw in sweeps_list:
                sa = SASampler(P, T, reads=32, sweeps=sw, seed=seed)
                w, b = fit_dfl(P, ztr, rtr, sa.mean, epochs, rng=np.random.default_rng(seed))
                r[f"sa_{sw}"] = regret(P, rte, predict(w, b, zte))
            rows.append(r)
            log(" ".join(f"{k}={v:.4f}" if isinstance(v, float) else f"{k}={v}" for k, v in r.items()))
    return rows
