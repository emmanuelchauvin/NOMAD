"""Analyses exploratoires du protocole GLM H3, faites apres le depouillement (6 decembre 2026).

Aucune n'etait fixee avant le tir : les p-valeurs ci-dessous sont descriptives, sans valeur
de test. Donnees : results_glm_h3/ (commit 41029bc), aucun nouveau run.

A. Point de depense egale par la depense cumulee : l'evolution est arretee au dernier appel
   ou sa depense cumulee ne depasse pas celle du tirage complet (1 359 appels).
   A1 : depense moyenne par run (meme k pour toutes les seeds).
   A2 : seed par seed (k propre a chaque seed, contre le tirage de la meme seed).
B. La progression de l'evolution ralentit-elle quand le code du champion grossit ?
   Fenetres de 85 appels. Pour chaque fenetre : taille du champion au debut (caracteres),
   effet a l'entrainement au debut (niveau), gain d'effet a l'entrainement dans la fenetre.
   B1 : dans chaque seed, Spearman taille / gain, puis partiel en retirant niveau et rang de
        la fenetre.
   B2 : entre seeds, a un meme moment (344 et 680 appels) : taille du champion contre gain
        jusqu'a 1 359 appels, partiel en retirant le niveau.

Usage : python scripts/analysis/glm_h3_exploratoire.py
"""
import glob, json, math, os, re, statistics, subprocess

EXE = os.path.abspath("target/frozen/nomad-h2-elagage.exe")
OUT = "results_glm_h3"
SEEDS = [10400 + 17 * r for r in range(24)]
BUDGET = 1359
PRICE_IN, PRICE_OUT = 0.0399, 0.0784
INVALID = -100.0
WIN = 85
med = statistics.median


def refs(seed):
    env = dict(os.environ, NOMAD_BP_PROFILE="weibull", NOMAD_FUEL_LIMIT="400000")
    out = subprocess.run([EXE, "eval", "--seed", str(seed), "--fuel", "400000", "--code",
                          "scripts/analysis/heuristics/best_fit.rs"],
                         capture_output=True, text=True, env=env).stdout
    found = re.findall(r"(\S+)\s*: valid=true \d+ bins \(excess: \+\d+\), Best-Fit: (\d+) \(excess: \+(\d+)\)", out)
    r = {lab: (int(b), int(b) - int(e)) for lab, b, e in found}
    assert "In-Dist" in r and "Valid" in r, (seed, out)
    return r


def eff(bins, ref):
    bf, l1 = ref
    return 100 * (bf - bins) / (bf - l1)


def champion_at(report, k):
    last = None
    for p in report["proposals"]:
        if p["llm_calls_consumed"] > k:
            break
        if p["is_new_best"]:
            last = p
    return last


def val_eff(p, ref):
    if p is None or not p["validation_is_valid"]:
        return INVALID
    return eff(p["validation_bins"], ref["Valid"])


def train_eff(p, ref):
    if p is None or not p["is_valid"]:
        return INVALID
    return eff(p["total_bins"], ref["In-Dist"])


def cum_cost(arm, seed):
    """Depense cumulee apres k appels, k = 0..n, essai qui a produit le rapport."""
    path = sorted(glob.glob(f"{OUT}/{arm}/usage_seed_{seed}_essai*.jsonl"))[-1]
    c = [0.0]
    for line in open(path, encoding="utf-8"):
        if line.strip():
            row = json.loads(line)
            c.append(c[-1] + (row.get("prompt_tokens") or 0) * PRICE_IN / 1e6
                     + (row.get("completion_tokens") or 0) * PRICE_OUT / 1e6)
    return c


def wilcoxon_exact(a, b):
    diffs = sorted((x - y for x, y in zip(a, b) if x != y), key=abs)
    n = len(diffs)
    if n == 0:
        return 0.0, 0, 1.0
    ranks2 = [0] * n
    i = 0
    while i < n:
        j = i
        while j + 1 < n and abs(diffs[j + 1]) == abs(diffs[i]):
            j += 1
        for k in range(i, j + 1):
            ranks2[k] = (i + 1) + (j + 1)
        i = j + 1
    total = sum(ranks2)
    w_plus = sum(r for r, d in zip(ranks2, diffs) if d > 0)
    counts = [0] * (total + 1)
    counts[0] = 1
    for r in ranks2:
        for s in range(total, r - 1, -1):
            counts[s] += counts[s - r]
    w_min = min(w_plus, total - w_plus)
    extreme = sum(c for s, c in enumerate(counts) if min(s, total - s) <= w_min)
    return w_plus / 2, n, extreme / (1 << n)


def ranks(x):
    order = sorted(range(len(x)), key=lambda i: x[i])
    r = [0.0] * len(x)
    i = 0
    while i < len(x):
        j = i
        while j + 1 < len(x) and x[order[j + 1]] == x[order[i]]:
            j += 1
        for k in range(i, j + 1):
            r[order[k]] = (i + j) / 2 + 1
        i = j + 1
    return r


def pearson(x, y):
    mx, my = statistics.fmean(x), statistics.fmean(y)
    sx = math.sqrt(sum((a - mx) ** 2 for a in x))
    sy = math.sqrt(sum((b - my) ** 2 for b in y))
    if sx == 0 or sy == 0:
        return float("nan")
    return sum((a - mx) * (b - my) for a, b in zip(x, y)) / (sx * sy)


def residuals(y, covs):
    """Residus de la regression lineaire de y sur les covariables (moindres carres)."""
    cols = [[1.0] * len(y)] + covs
    m = len(cols)
    xtx = [[sum(a * b for a, b in zip(cols[i], cols[j])) for j in range(m)] for i in range(m)]
    xty = [sum(a * b for a, b in zip(cols[i], y)) for i in range(m)]
    # elimination de Gauss
    aug = [row[:] + [v] for row, v in zip(xtx, xty)]
    for c in range(m):
        piv = max(range(c, m), key=lambda r: abs(aug[r][c]))
        aug[c], aug[piv] = aug[piv], aug[c]
        if abs(aug[c][c]) < 1e-12:
            continue
        for r in range(m):
            if r != c:
                f = aug[r][c] / aug[c][c]
                aug[r] = [a - f * b for a, b in zip(aug[r], aug[c])]
    beta = [aug[i][m] / aug[i][i] if abs(aug[i][i]) > 1e-12 else 0.0 for i in range(m)]
    return [yi - sum(b * col[k] for b, col in zip(beta, cols)) for k, yi in enumerate(y)]


def spearman(x, y, covs=()):
    rx, ry = ranks(x), ranks(y)
    if covs:
        rc = [ranks(c) for c in covs]
        rx, ry = residuals(rx, rc), residuals(ry, rc)
    return pearson(rx, ry)


def perm_p(x, y, covs=(), n=20000, seed=1):
    """p bilateral par permutation de y (rangs residualises si covariables)."""
    import random
    rnd = random.Random(seed)
    obs = abs(spearman(x, y, covs))
    rx, ry = ranks(x), ranks(y)
    if covs:
        rc = [ranks(c) for c in covs]
        rx, ry = residuals(rx, rc), residuals(ry, rc)
    hits = 0
    ry = list(ry)
    for _ in range(n):
        rnd.shuffle(ry)
        if abs(pearson(rx, ry)) >= obs - 1e-12:
            hits += 1
    return (hits + 1) / (n + 1)


R = {s: refs(s) for s in SEEDS}
rep = {a: {s: json.load(open(f"{OUT}/{a}/run_seed_{s}_{a}.json", encoding="utf-8"))
           for s in SEEDS} for a in ("evolution", "tirage")}
cost = {a: {s: cum_cost(a, s) for s in SEEDS} for a in ("evolution", "tirage")}
for a in cost:
    for s in SEEDS:
        assert len(cost[a][s]) == BUDGET + 1, (a, s, len(cost[a][s]))

tir_full = {s: val_eff(champion_at(rep["tirage"][s], BUDGET), R[s]) for s in SEEDS}


def h2_test(label, k_of_seed):
    evo = [val_eff(champion_at(rep["evolution"][s], k_of_seed[s]), R[s]) for s in SEEDS]
    tir = [tir_full[s] for s in SEEDS]
    d = [x - y for x, y in zip(evo, tir)]
    w, n, p = wilcoxon_exact(evo, tir)
    print(f"   {label} : evo mediane {med(evo):.1f} %, tirage {med(tir):.1f} %, ecart median "
          f"{med(d):.1f} points, gagnees {sum(x > 0 for x in d)}, perdues {sum(x < 0 for x in d)}, "
          f"egalites {sum(x == 0 for x in d)} ; W+ = {w}, n = {n}, p = {p:.4f}")


# ------------------------------------------------------------------ A
print("== A. Point de depense egale par la depense cumulee")
mean_evo = [statistics.fmean(cost["evolution"][s][k] for s in SEEDS) for k in range(BUDGET + 1)]
mean_tir = statistics.fmean(cost["tirage"][s][BUDGET] for s in SEEDS)
k_pool = max(k for k in range(BUDGET + 1) if mean_evo[k] <= mean_tir)
print(f"   depense moyenne d'un run de tirage : {mean_tir:.4f} $ ; evolution complete : {mean_evo[BUDGET]:.4f} $")
print(f"   depense moyenne de l'evolution a 393 appels (k* du protocole) : {mean_evo[393]:.4f} $ "
      f"({100 * mean_evo[393] / mean_tir:.0f} % du tirage)")
print(f"   A1 : k (depense moyenne cumulee <= tirage) = {k_pool} ; a {k_pool} : {mean_evo[k_pool]:.4f} $")
k_seed = {s: max(k for k in range(BUDGET + 1) if cost["evolution"][s][k] <= cost["tirage"][s][BUDGET])
          for s in SEEDS}
ks = sorted(k_seed.values())
print(f"   A2 : k par seed : mediane {med(ks):.0f}, min {ks[0]}, max {ks[-1]}")
print("      " + ", ".join(f"{s}:{k_seed[s]}" for s in SEEDS))
h2_test("k* = 393 (protocole, rappel)", {s: 393 for s in SEEDS})
h2_test(f"A1, k = {k_pool}", {s: k_pool for s in SEEDS})
h2_test("A2, k par seed", k_seed)

# ------------------------------------------------------------------ B
print("\n== B. Taille du code du champion et progression de l'evolution (entrainement)")
bounds = list(range(WIN, BUDGET, WIN)) + [BUDGET]  # 85, 170, ..., 1275, 1359
starts = bounds[:-1]
print("   taille (caracteres) et effet a l'entrainement du champion, medianes sur 24 seeds :")
for k in (85, 170, 344, 680, 1020, 1359):
    sz = [len(champion_at(rep["evolution"][s], k)["logic_code"]) for s in SEEDS]
    lv = [train_eff(champion_at(rep["evolution"][s], k), R[s]) for s in SEEDS]
    szt = [len(champion_at(rep["tirage"][s], k)["logic_code"]) for s in SEEDS]
    print(f"      {k:4d} appels : evolution {med(sz):6.0f} car., effet {med(lv):5.1f} % | tirage {med(szt):5.0f} car.")

rows = {}
for s in SEEDS:
    r = rep["evolution"][s]
    rows[s] = []
    for i, (a, b) in enumerate(zip(starts, bounds[1:])):
        ca, cb = champion_at(r, a), champion_at(r, b)
        lv = train_eff(ca, R[s])
        gain = (train_eff(cb, R[s]) - lv) * WIN / (b - a)  # ramene a 85 appels
        rows[s].append((i, len(ca["logic_code"]), lv, gain))

print("\n   gain median par fenetre de 85 appels (points d'effet a l'entrainement) :")
for i, a in enumerate(starts):
    g = [rows[s][i][3] for s in SEEDS]
    sz = [rows[s][i][1] for s in SEEDS]
    print(f"      {a:4d}-{bounds[i + 1]:4d} : gain median {med(g):5.2f}, moyen {statistics.fmean(g):5.2f}, "
          f"fenetres sans gain {sum(x == 0 for x in g):2d}/24, taille mediane au debut {med(sz):6.0f}")

print("\n   B1. Dans chaque seed (15 fenetres) : Spearman taille au debut / gain")
raw, part = [], []
for s in SEEDS:
    idx = [x[0] for x in rows[s]]
    sz = [x[1] for x in rows[s]]
    lv = [x[2] for x in rows[s]]
    g = [x[3] for x in rows[s]]
    rho = spearman(sz, g)
    rp = spearman(sz, g, [lv, idx])
    raw.append(rho)
    part.append(rp)
    print(f"      {s} : rho {rho:+.2f}, partiel (niveau, rang) {rp:+.2f}, taille {min(sz)}-{max(sz)}")
for label, v in (("brut", raw), ("partiel", part)):
    v = [x for x in v if not math.isnan(x)]
    w, n, p = wilcoxon_exact(v, [0] * len(v))
    print(f"      {label} : rho median {med(v):+.2f}, negatifs {sum(x < 0 for x in v)}/{len(v)} ; "
          f"Wilcoxon contre 0 : p = {p:.4f}")

print("\n   B2. Entre seeds, a un meme moment : taille du champion contre gain jusqu'a 1 359")
for k in (344, 680):
    sz = [len(champion_at(rep["evolution"][s], k)["logic_code"]) for s in SEEDS]
    lv = [train_eff(champion_at(rep["evolution"][s], k), R[s]) for s in SEEDS]
    g = [train_eff(champion_at(rep["evolution"][s], BUDGET), R[s]) - l for s, l in zip(SEEDS, lv)]
    gv = [val_eff(champion_at(rep["evolution"][s], BUDGET), R[s]) - val_eff(champion_at(rep["evolution"][s], k), R[s])
          for s in SEEDS]
    print(f"      a {k} appels : taille mediane {med(sz):.0f} ; gain median entrainement {med(g):.1f}, validation {med(gv):.1f}")
    print(f"         taille/gain entrainement : rho {spearman(sz, g):+.2f} (p perm {perm_p(sz, g):.3f}), "
          f"partiel niveau {spearman(sz, g, [lv]):+.2f} (p perm {perm_p(sz, g, [lv]):.3f})")
    print(f"         taille/gain validation   : rho {spearman(sz, gv):+.2f} (p perm {perm_p(sz, gv):.3f}), "
          f"partiel niveau {spearman(sz, gv, [lv]):+.2f} (p perm {perm_p(sz, gv, [lv]):.3f})")
    print(f"         niveau/gain entrainement : rho {spearman(lv, g):+.2f}")
