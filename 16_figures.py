#!/usr/bin/env python3
"""
16_figures.py - Figures for the report, README and slides.

Two kinds of figures:
  * from the database (needs 07 and 06 to have run):
      overview_2011_2018.png     daily anomalous area vs Dst, 8 years
      storm_timeseries.png       one storm: anomalous area (CODE, ESA) and Dst
      storm_maps.png             one storm: dTEC of anomalous cells at the
                                 epochs of largest positive / negative area
      storm_frequency_maps.png   how often each cell is anomalous during
                                 severe storms, with zonal means
      storm_footprints.png       largest event area against minimum Dst, all storms,
                                 with Spearman correlations (also results/*.csv)
      storm_animation.gif        (with --animate) the storm epoch by epoch
  * from numbers measured earlier in this project (constants below, copied
    from the outputs of 05, 10/11 and 08):
      pipeline.png, benchmark.png, variant_scan.png, storm_class.png

Usage (PowerShell, from the scripts folder):
    python 16_figures.py                       # report size, CODE
    python 16_figures.py --format slide        # larger text for slides
    python 16_figures.py --static-only         # no database needed
    python 16_figures.py --animate             # also the GIF for the README
    python 16_figures.py --only footprints     # one figure only

Connection: like the other scripts, the password comes from pgpass.conf or
PGPASSWORD, never from this file.
Needs: matplotlib (pip install matplotlib), numpy, psycopg.
"""
import argparse
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt                     # noqa: E402
import matplotlib.dates as mdates                   # noqa: E402
from matplotlib.colors import ListedColormap, TwoSlopeNorm  # noqa: E402
from matplotlib.ticker import FuncFormatter         # noqa: E402

HERE = Path(__file__).resolve().parent
MERKEZ_ID = {"codg": 1, "esag": 2}
NAME = {1: "CODE", 2: "ESA"}

POS = "#B2182B"      # positive anomaly (dark red)
NEG = "#2166AC"      # negative anomaly (blue)
GREY = "#6B6B6B"
LIGHT = "#E9E9E9"
DARK = "#222222"

# GIM grid (IONEX, 180 deg column dropped): hucre_id = lat_idx * 72 + lon_idx
LAT = 87.5 - 2.5 * np.arange(71)
LON = -180.0 + 5.0 * np.arange(72)
LAT_EDGES = np.concatenate([[88.75], LAT - 1.25])
LON_EDGES = np.concatenate([LON - 2.5, [LON[-1] + 2.5, LON[-1] + 7.5]])


def wrap(g):
    """Repeat the -180 deg column at +180 so the map has no gap at the dateline."""
    return np.concatenate([g, g[:, :1]], axis=1)

# ---------------------------------------------------------------------------
# Numbers measured in this project (not recomputed here)
# 05_kiyaslama.sql, warm cache, ms: (label, without indexes, with indexes)
BENCHMARK = [
    ("S1  one cell, one year", 1597.0, 5.3),
    ("S2  one cell, all 8 years", 6681.0, 439.0),
    ("S3  all cells, 48 h storm window", 1050.0, 111.0),
    ("S4  Turkey box, one epoch", 842.0, 2.0),
]
# 10_parametre_tarama.py / results/tarama_v2.txt, pooled 2012 + 2015 + 2017, CODE:
# (role, label, k, false alarm %, AUC severe vs quiet, positive - negative bias)
# v0 = baseline (trailing 27-day median +- IQR, TECU), run 'geri27'
VARIANTS = [
    ("baseline", "baseline v0  trailing 27 d", 1.5, 7.77, 0.847, 2.92),
    ("baseline", "baseline v0  trailing 27 d", 3.0, 0.35, 0.856, 0.44),
    ("step", "v1  centred 15 d", 2.0, 1.65, 0.931, 1.05),
    ("step", "v1 + storms excluded", 2.0, 1.99, 0.954, 1.23),
    ("final", "v2  log + storms excluded", 3.0, 0.73, 0.943, -0.13),
]
# 08_anomali_ozet.sql, 2011-2018, area-weighted anomalous area (%)
STORM_CLASS = [
    # centre, version, quiet, moderate, severe
    ("CODE", "v1", 1.91, 6.35, 14.12),
    ("CODE", "v2", 0.80, 3.78, 10.22),
    ("ESA", "v1", 1.74, 6.43, 13.78),
    ("ESA", "v2", 0.71, 3.86, 10.32),
]


# ---------------------------------------------------------------------------
def style(fmt):
    """Figure width (in) and font sizes for the place of use."""
    if fmt == "slide":
        width, sizes = 12.0, (22, 20, 18)
    else:                                   # A4 text width with 2.5 cm margins
        width, sizes = 6.3, (9, 8, 7)
    base, mid, small = sizes
    plt.rcParams.update({
        "font.family": "DejaVu Sans",
        "font.size": base, "axes.labelsize": base, "axes.titlesize": base,
        "legend.fontsize": mid, "xtick.labelsize": small, "ytick.labelsize": small,
        "axes.spines.top": False, "axes.spines.right": False,
        "axes.titlelocation": "left", "axes.titleweight": "normal",
        "legend.frameon": False, "xtick.direction": "out", "ytick.direction": "out",
        "savefig.dpi": 300, "savefig.bbox": "tight", "savefig.pad_inches": 0.05,
        "figure.dpi": 100, "lines.linewidth": 1.2 if fmt == "report" else 2.2,
    })
    return width, sizes


def save(fig, out, name):
    path = out / name
    fig.savefig(path)
    plt.close(fig)
    print(f"  {path.name}")


def lon_fmt(v, _):
    v = ((v + 180) % 360) - 180
    if abs(v) < 1e-6 or abs(abs(v) - 180) < 1e-6:
        return f"{abs(v):.0f}°"
    return f"{abs(v):.0f}°{'E' if v > 0 else 'W'}"


def lat_fmt(v, _):
    if abs(v) < 1e-6:
        return "0°"
    return f"{abs(v):.0f}°{'N' if v > 0 else 'S'}"


def load_coast(path):
    """Natural Earth 1:110m coastlines as a list of (lon, lat) arrays."""
    if not path.exists():
        print(f"  (coastlines not found: {path}; maps drawn without them)")
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    lines = []
    for f in data["features"]:
        g = f["geometry"]
        parts = [g["coordinates"]] if g["type"] == "LineString" else g["coordinates"]
        lines += [np.asarray(p, dtype=float) for p in parts]
    return lines


def map_axes(ax, coast, small):
    for c in coast:
        ax.plot(c[:, 0], c[:, 1], color=DARK, lw=0.4, zorder=3)
    ax.set_xlim(-180, 180)
    ax.set_ylim(-90, 90)
    ax.set_aspect("equal")
    ax.set_xticks(np.arange(-180, 181, 60))
    ax.set_yticks(np.arange(-90, 91, 30))
    ax.xaxis.set_major_formatter(FuncFormatter(lon_fmt))
    ax.yaxis.set_major_formatter(FuncFormatter(lat_fmt))
    for s in ("top", "right"):
        ax.spines[s].set_visible(True)
    ax.tick_params(labelsize=small)


def subsolar(t):
    """Approximate subsolar point (deg) at UTC time t."""
    doy = t.timetuple().tm_yday + (t.hour + t.minute / 60) / 24
    g = 2 * math.pi / 365.0 * (doy - 1)
    decl = (0.006918 - 0.399912 * math.cos(g) + 0.070257 * math.sin(g)
            - 0.006758 * math.cos(2 * g) + 0.000907 * math.sin(2 * g)
            - 0.002697 * math.cos(3 * g) + 0.00148 * math.sin(3 * g))
    eqt = 229.18 * (0.000075 + 0.001868 * math.cos(g) - 0.032077 * math.sin(g)
                    - 0.014615 * math.cos(2 * g) - 0.040849 * math.sin(2 * g))
    ut_min = t.hour * 60 + t.minute
    lon = -(ut_min - 720 + eqt) / 4.0
    lon = ((lon + 180) % 360) - 180
    return lon, math.degrees(decl)


# ---------------------------------------------------------------------------
# Static figures
def fig_pipeline(out, width, sizes):
    base, mid, small = sizes
    fig, ax = plt.subplots(figsize=(width, width * 0.52))
    ax.set_xlim(0, 100)
    ax.set_ylim(0, 52)
    ax.axis("off")

    def box(x, y, w, h, title, body, fc):
        ax.add_patch(plt.Rectangle((x, y), w, h, fc=fc, ec=DARK, lw=0.8))
        ax.text(x + w / 2, y + h - 2.2, title, ha="center", va="top", fontsize=mid,
                fontweight="bold", color=DARK)
        ax.text(x + w / 2, y + h - 7.6, body, ha="center", va="top", fontsize=small,
                color=DARK, linespacing=1.25)

    def arrow(x0, y0, x1, y1):
        ax.annotate("", xy=(x1, y1), xytext=(x0, y0),
                    arrowprops=dict(arrowstyle="-|>", color=DARK, lw=0.9))

    src, db, step = "#FFFFFF", "#DCE6F2", "#F2F2F2"
    # row 1: data -> database
    box(1, 31, 20, 19, "Input data", "CODE + ESA IONEX\n2011–2018\nDst, Kp", src)
    box(27, 31, 20, 19, "Load (02, 03)", "parse IONEX, COPY\nB-tree + BRIN\nindexes", step)
    box(53, 31, 22, 19, "PostGIS tables", "tec_olcum\n452 M rows,\npartitioned by year", db)
    box(79, 31, 20, 19, "Storms (06)", "Dst ≤ −50 nT:\nstorm events,\nquiet days", step)
    # row 2: analysis
    box(1, 1, 22, 24, "Detect (07)", "robust baseline\n±7 d, log scale,\nstorm days excluded\nk = 3 × IQR", step)
    box(27, 1, 23, 24, "Cluster (12)", "ST_ClusterDBSCAN\nper epoch;\nST_Intersects links\nepochs into events", step)
    box(54, 1, 24, 24, "Validate (13, 15)", "storm matching,\nCODE–ESA match,\npermutation test", step)
    box(82, 1, 17, 24, "Outputs", "event catalogue,\nfigures, report", src)
    arrow(21, 40.5, 27, 40.5)
    arrow(47, 40.5, 53, 40.5)
    arrow(79, 40.5, 75, 40.5)
    arrow(64, 31, 12, 25)
    arrow(23, 13, 27, 13)
    arrow(50, 13, 54, 13)
    arrow(78, 13, 82, 13)
    save(fig, out, "pipeline.png")


def fig_benchmark(out, width, sizes):
    base, mid, small = sizes
    fig, ax = plt.subplots(figsize=(width, width * 0.42))
    n = len(BENCHMARK)
    y = np.arange(n)[::-1]
    for yi, (lab, slow, fast) in zip(y, BENCHMARK):
        ax.plot([fast, slow], [yi, yi], color="#BBBBBB", lw=2, zorder=1)
        ax.scatter([slow], [yi], s=36, color=GREY, zorder=2)
        ax.scatter([fast], [yi], s=36, color=NEG, zorder=3)
        ax.text(slow * 1.35, yi, f"{slow / fast:,.0f}× faster", va="center",
                fontsize=small, color=DARK)
    ax.set_yticks(y)
    ax.set_yticklabels([b[0] for b in BENCHMARK])
    ax.set_xscale("log")
    ax.set_xlim(1, 1e5)
    ax.xaxis.set_major_formatter(FuncFormatter(
        lambda v, _: {1: "1", 10: "10", 100: "100", 1000: "1k", 1e4: "10k", 1e5: "100k"}.get(v, "")))
    ax.set_xlabel("Query time (ms, log scale, warm cache)")
    ax.set_ylim(-0.6, n - 0.4)
    ax.scatter([], [], s=36, color=NEG, label="with indexes")
    ax.scatter([], [], s=36, color=GREY, label="without indexes")
    ax.legend(loc="lower right", handletextpad=0.2)
    ax.set_title("Indexes cut query times from seconds to milliseconds")
    save(fig, out, "benchmark.png")


def fig_variant_scan(out, width, sizes):
    base, mid, small = sizes
    fig, ax = plt.subplots(figsize=(width, width * 0.58))
    # label placement (points), chosen so that labels clear each other
    offsets = {
        ("baseline", 1.5): (-9, 0, "right", "center"),
        ("baseline", 3.0): (9, 0, "left", "center"),
        ("step", "v1  centred 15 d"): (9, -2, "left", "center"),
        ("step", "v1 + storms excluded"): (9, 2, "left", "center"),
        ("final", None): (0, 9, "center", "bottom"),
    }
    for role, lab, k, fa, auc, bias in VARIANTS:
        if role == "baseline":
            ax.scatter([fa], [auc], s=40, marker="s", facecolor="white",
                       edgecolor=POS, linewidth=1.3, zorder=3)
            col, weight, key = POS, "normal", (role, k)
        elif role == "final":
            ax.scatter([fa], [auc], s=60, color=NEG, edgecolor=DARK, zorder=3)
            col, weight, key = DARK, "bold", (role, None)
        else:
            ax.scatter([fa], [auc], s=36, color=GREY, edgecolor="none", zorder=3)
            col, weight, key = GREY, "normal", (role, lab)
        dx, dy, ha, va = offsets[key]
        ax.annotate(f"{lab} (k = {k:g})\nsign bias {bias:+.2f}", (fa, auc),
                    xytext=(dx, dy), textcoords="offset points", ha=ha, va=va,
                    fontsize=small, color=col, fontweight=weight)
    ax.set_xscale("log")
    ax.set_xlim(0.2, 14)
    ax.set_xticks([0.3, 1, 3, 10])
    ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:g}"))
    ax.xaxis.set_minor_formatter(FuncFormatter(lambda v, _: ""))
    ax.set_ylim(0.83, 0.98)
    ax.set_xlabel("False alarms on quiet days (% of area, log scale)")
    ax.set_ylabel("AUC, severe storm vs quiet epochs")
    ax.set_title("Advanced method vs baseline: better storm separation, less sign bias (CODE)")
    ax.text(0.98, 0.40, "\u2191 higher AUC = better\n\u2190 fewer false alarms = better",
            transform=ax.transAxes, ha="right", va="center", fontsize=small, color=GREY)
    save(fig, out, "variant_scan.png")


def fig_storm_class(out, width, sizes):
    base, mid, small = sizes
    fig, axes = plt.subplots(1, 2, figsize=(width, width * 0.42), sharey=True)
    classes = ["quiet", "moderate", "severe"]
    x = np.arange(3)
    bw = 0.36
    for ax, centre in zip(axes, ("CODE", "ESA")):
        rows = {v: vals for c, v, *vals in STORM_CLASS if c == centre}
        for i, (ver, col) in enumerate((("v1", "#BDBDBD"), ("v2", NEG))):
            vals = rows[ver]
            xs = x + (i - 0.5) * bw
            ax.bar(xs, vals, bw, color=col, label=ver)
            for xi, v in zip(xs, vals):
                ax.text(xi, v + 0.25, f"{math.floor(v * 10 + 0.5) / 10:.1f}", ha="center",
                        va="bottom", fontsize=small)
        r1 = rows["v1"][2] / rows["v1"][0]
        r2 = rows["v2"][2] / rows["v2"][0]
        ax.text(0.02, 0.97, f"{centre}\nsevere / quiet:\nv1 {r1:.1f}×, v2 {r2:.1f}×",
                transform=ax.transAxes, va="top", fontsize=small, color=DARK)
        ax.set_xticks(x)
        ax.set_xticklabels(classes)
        ax.set_ylim(0, 16.5)
    axes[0].set_ylabel("Anomalous area (% of globe)")
    axes[1].tick_params(labelleft=False)
    fig.suptitle("The final method (v2) separates storms from quiet days more sharply",
                 x=0.01, ha="left", fontsize=base)
    fig.tight_layout(w_pad=0.6, rect=(0, 0, 1, 0.93))
    h, l = axes[0].get_legend_handles_labels()
    fig.legend(h, l, loc="upper right", ncol=2, bbox_to_anchor=(0.995, 0.955),
               handlelength=1.2, columnspacing=1.0)
    save(fig, out, "storm_class.png")


# ---------------------------------------------------------------------------
# Database figures
def fig_overview(conn, out, width, sizes, mid_id):
    base, mid, small = sizes
    with conn.cursor() as cur:
        cur.execute("""
            SELECT date_trunc('day', epok) AS gun,
                   max(100.0 * alan_pozitif_km2 / nullif(alan_gecerli_km2, 0)),
                   max(100.0 * alan_negatif_km2 / nullif(alan_gecerli_km2, 0))
            FROM anomali_ozet WHERE merkez_id = %s GROUP BY 1 ORDER BY 1""", (mid_id,))
        a = cur.fetchall()
        cur.execute("""SELECT date_trunc('day', zaman), min(dst_nt) FROM dst_saatlik
                       GROUP BY 1 ORDER BY 1""")
        d = cur.fetchall()
    if not a:
        print("  overview: no rows in anomali_ozet, skipped")
        return
    t = np.array([r[0] for r in a])
    pos = np.array([r[1] or 0 for r in a], float)
    neg = np.array([r[2] or 0 for r in a], float)
    td = np.array([r[0] for r in d])
    dst = np.array([r[1] for r in d], float)
    keep = (td >= t[0]) & (td <= t[-1])
    td, dst = td[keep], dst[keep]

    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(width, width * 0.62), sharex=True,
                                   gridspec_kw={"height_ratios": [1.6, 1], "hspace": 0.12})
    ax1.fill_between(t, 0, pos, step="mid", color=POS, lw=0)
    ax1.fill_between(t, 0, -neg, step="mid", color=NEG, lw=0)
    ax1.axhline(0, color=DARK, lw=0.5)
    ax1.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{abs(v):.0f}"))
    lim = max(pos.max(), neg.max()) * 1.08
    ax1.set_ylim(-lim, lim)
    ax1.set_ylabel("Daily max. anomalous\narea (% of globe)")
    ax1.text(0.005, 0.96, "positive", transform=ax1.transAxes, color=POS, va="top", fontsize=mid)
    ax1.text(0.005, 0.04, "negative", transform=ax1.transAxes, color=NEG, va="bottom", fontsize=mid)
    i = int(np.argmax(neg))
    ax1.annotate(f"{t[i]:%d %b %Y}", (t[i], -neg[i]), xytext=(12, 0),
                 textcoords="offset points", va="center", fontsize=small,
                 arrowprops=dict(arrowstyle="-", color=GREY, lw=0.6))
    ax2.plot(td, dst, color=GREY, lw=0.6)
    for lev, lab in ((-50, "moderate"), (-100, "severe")):
        ax2.axhline(lev, color=DARK, lw=0.6, ls="--")
        ax2.annotate(lab, xy=(1.0, lev), xycoords=("axes fraction", "data"), xytext=(4, 0),
                     textcoords="offset points", va="center", ha="left", fontsize=small,
                     color=DARK, annotation_clip=False)
    ax2.set_ylabel("Daily min. Dst (nT)")
    ax2.xaxis.set_major_locator(mdates.YearLocator())
    ax2.xaxis.set_major_formatter(mdates.DateFormatter("%Y"))
    ax1.set_title(f"Large anomalous areas line up with storms ({NAME[mid_id]}, "
                  f"{t[0]:%Y}–{t[-1]:%Y})")
    save(fig, out, "overview_2011_2018.png")


def storm_window(conn, start, end):
    with conn.cursor() as cur:
        cur.execute("""SELECT zaman, dst_nt FROM dst_saatlik
                       WHERE zaman >= %s AND zaman < %s ORDER BY zaman""", (start, end))
        return cur.fetchall()


def fig_storm_timeseries(conn, out, width, sizes, start, end):
    base, mid, small = sizes
    with conn.cursor() as cur:
        cur.execute("""
            SELECT merkez_id, epok,
                   100.0 * alan_pozitif_km2 / nullif(alan_gecerli_km2, 0),
                   100.0 * alan_negatif_km2 / nullif(alan_gecerli_km2, 0)
            FROM anomali_ozet WHERE epok >= %s AND epok < %s
            ORDER BY merkez_id, epok""", (start, end))
        rows = cur.fetchall()
    dst = storm_window(conn, start, end)
    if not rows or not dst:
        print("  storm time series: no data in window, skipped")
        return
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(width, width * 0.62), sharex=True,
                                   gridspec_kw={"height_ratios": [1.6, 1], "hspace": 0.12})
    peak = 0.0
    for mid_id, ls, mk in ((1, "-", None), (2, "--", "o")):
        r = [x for x in rows if x[0] == mid_id]
        if not r:
            continue
        t = [x[1] for x in r]
        p = np.array([x[2] or 0 for x in r], float)
        n = np.array([x[3] or 0 for x in r], float)
        peak = max(peak, n.max())
        ms = 2.5 if plt.rcParams["font.size"] < 12 else 5
        ax1.plot(t, p, color=POS, ls=ls, marker=mk, ms=ms, label=f"{NAME[mid_id]} positive")
        ax1.plot(t, n, color=NEG, ls=ls, marker=mk, ms=ms, label=f"{NAME[mid_id]} negative")
    ax1.set_ylabel("Anomalous area\n(% of globe)")
    ax1.set_ylim(0, max(peak, 1.0) * 1.35)
    ax1.legend(loc="upper right", ncol=2, handlelength=2.2)
    tz = [x[0] for x in dst]
    dz = np.array([x[1] for x in dst], float)
    ax2.plot(tz, dz, color=DARK)
    ax2.axhline(-100, color=GREY, lw=0.6, ls="--")
    ax2.text(tz[0], -100, "severe (−100 nT)", va="bottom", fontsize=small, color=GREY)
    ax2.set_ylabel("Dst (nT)")
    ax2.xaxis.set_major_locator(mdates.DayLocator())
    ax2.xaxis.set_major_formatter(mdates.DateFormatter("%d %b"))
    ax2.set_xlabel(f"{start:%Y} (UT)")
    tmin = tz[int(np.argmin(dz))]
    dmin = f"{dz.min():.0f}".replace("-", "−")
    ax1.set_title(f"Storm of {tmin:%d %B %Y} (Dst {dmin} nT): negative anomalies "
                  f"reached {peak:.0f}% of the globe")
    save(fig, out, "storm_timeseries.png")


def fig_storm_maps(conn, out, width, sizes, start, end, mid_id, coast):
    base, mid, small = sizes
    with conn.cursor() as cur:
        cur.execute("""
            SELECT epok, 100.0 * alan_pozitif_km2 / nullif(alan_gecerli_km2, 0) AS p,
                         100.0 * alan_negatif_km2 / nullif(alan_gecerli_km2, 0) AS n
            FROM anomali_ozet WHERE merkez_id = %s AND epok >= %s AND epok < %s""",
                    (mid_id, start, end))
        ozet = cur.fetchall()
    if not ozet:
        print("  storm maps: no data in window, skipped")
        return
    ep_pos = max(ozet, key=lambda r: r[1] or 0)
    ep_neg = max(ozet, key=lambda r: r[2] or 0)

    fig = plt.figure(figsize=(width, width * 1.12))
    gs = fig.add_gridspec(3, 1, height_ratios=[1, 1, 0.07], hspace=0.32)
    norm = TwoSlopeNorm(vmin=-100, vcenter=0, vmax=200)
    cmap = plt.get_cmap("RdBu_r")
    mesh = None
    for k, (ep, p, n) in enumerate((ep_pos, ep_neg)):
        with conn.cursor() as cur:
            cur.execute("""SELECT hucre_id, tec, medyan FROM tec_anomali
                           WHERE merkez_id = %s AND epok = %s""", (mid_id, ep))
            cells = cur.fetchall()
        grid = np.full((71, 72), np.nan)
        for hid, tec, med in cells:
            if med and med > 0:
                grid[hid // 72, hid % 72] = 100.0 * (tec - med) / med
        ax = fig.add_subplot(gs[k])
        ax.pcolormesh(LON_EDGES, LAT_EDGES, np.zeros((71, 73)), cmap=ListedColormap([LIGHT]),
                      shading="flat", zorder=0)
        mesh = ax.pcolormesh(LON_EDGES, LAT_EDGES, np.ma.masked_invalid(wrap(grid)), cmap=cmap,
                             norm=norm, shading="flat", zorder=1)
        map_axes(ax, coast, small)
        slon, slat = subsolar(ep)
        ax.scatter([slon], [slat], marker="o", s=40, facecolor="#FFD23F", edgecolor=DARK,
                   lw=0.7, zorder=4)
        ax.annotate("subsolar point", (slon, slat), xytext=(6, 6), textcoords="offset points",
                    fontsize=small, color=DARK, zorder=4)
        ax.set_title(f"{ep:%d %b %Y %H:%M} UT: positive {p or 0:.0f}%, "
                     f"negative {n or 0:.0f}% of the globe ({NAME[mid_id]})")
    cax = fig.add_subplot(gs[2])
    cb = fig.colorbar(mesh, cax=cax, orientation="horizontal", extend="max")
    cb.set_ticks([-100, -50, 0, 50, 100, 150, 200])
    cb.set_label("dTEC of anomalous cells (% of baseline median); grey = not anomalous")
    save(fig, out, "storm_maps.png")


def fig_storm_frequency(conn, out, width, sizes, mid_id, coast):
    base, mid, small = sizes
    with conn.cursor() as cur:
        cur.execute("""
            WITH win AS (
                SELECT tstzrange(min_zaman - interval '24 hours',
                                 min_zaman + interval '48 hours') AS r
                FROM firtina_olay WHERE sinif = 'siddetli'),
            ep AS (
                SELECT DISTINCT o.epok FROM anomali_ozet o JOIN win ON win.r @> o.epok
                WHERE o.merkez_id = %(m)s)
            SELECT a.hucre_id, a.isaret, count(*)
            FROM tec_anomali a JOIN ep USING (epok)
            WHERE a.merkez_id = %(m)s GROUP BY a.hucre_id, a.isaret""", {"m": mid_id})
        cnt = cur.fetchall()
        cur.execute("""
            WITH win AS (
                SELECT tstzrange(min_zaman - interval '24 hours',
                                 min_zaman + interval '48 hours') AS r
                FROM firtina_olay WHERE sinif = 'siddetli')
            SELECT (SELECT count(*) FROM win),
                   count(DISTINCT o.epok)
            FROM anomali_ozet o JOIN win ON win.r @> o.epok WHERE o.merkez_id = %s""", (mid_id,))
        n_storm, n_ep = cur.fetchone()
    if not n_ep:
        print("  storm frequency: no severe-storm epochs, skipped")
        return
    f = {1: np.zeros((71, 72)), -1: np.zeros((71, 72))}
    for hid, s, c in cnt:
        f[s][hid // 72, hid % 72] = 100.0 * c / n_ep
    vmax = max(np.percentile(f[1], 99.5), np.percentile(f[-1], 99.5), 1.0)

    fig = plt.figure(figsize=(width, width * 0.86))
    gs = fig.add_gridspec(2, 3, width_ratios=[1, 0.2, 0.03], hspace=0.32, wspace=0.12)
    for k, (s, cm, col, lab) in enumerate(((1, "Reds", POS, "positive"),
                                           (-1, "Blues", NEG, "negative"))):
        ax = fig.add_subplot(gs[k, 0])
        m = ax.pcolormesh(LON_EDGES, LAT_EDGES, wrap(f[s]), cmap=cm, vmin=0, vmax=vmax,
                          shading="flat")
        map_axes(ax, coast, small)
        ax.set_title(f"{lab.capitalize()} anomalies: share of severe-storm epochs")
        zx = fig.add_subplot(gs[k, 1], sharey=ax)
        zx.plot(f[s].mean(axis=1), LAT, color=col)
        zx.set_xlim(0, None)
        zx.tick_params(labelleft=False, labelsize=small)
        zx.set_xlabel("zonal mean (%)", fontsize=small)
        cax = fig.add_subplot(gs[k, 2])
        cb = fig.colorbar(m, cax=cax, extend="max")
        cb.ax.tick_params(labelsize=small)
        cb.set_label("% of epochs", fontsize=small)
    fig.suptitle(f"Where anomalies occur during severe storms ({NAME[mid_id]}, "
                 f"{n_storm} storms, {n_ep:,} epochs)", x=0.01, ha="left", fontsize=base)
    save(fig, out, "storm_frequency_maps.png")


def fig_animation(conn, out, start, end, mid_id, coast, step, fps):
    """GIF of one storm: anomalous cells per epoch, with Dst and a time cursor."""
    from matplotlib.animation import FuncAnimation, PillowWriter
    with conn.cursor() as cur:
        cur.execute("""SELECT epok, 100.0 * alan_pozitif_km2 / nullif(alan_gecerli_km2, 0),
                              100.0 * alan_negatif_km2 / nullif(alan_gecerli_km2, 0)
                       FROM anomali_ozet WHERE merkez_id = %s AND epok >= %s AND epok < %s
                       ORDER BY epok""", (mid_id, start, end))
        ozet = cur.fetchall()[::step]
        cur.execute("""SELECT epok, hucre_id, tec, medyan FROM tec_anomali
                       WHERE merkez_id = %s AND epok >= %s AND epok < %s""", (mid_id, start, end))
        cells = cur.fetchall()
    dst = storm_window(conn, start, end)
    if not ozet:
        print("  animation: no data in window, skipped")
        return
    grids = {}
    for ep, hid, tec, med in cells:
        g = grids.setdefault(ep, np.full((71, 72), np.nan))
        if med and med > 0:
            g[hid // 72, hid % 72] = 100.0 * (tec - med) / med

    plt.rcParams.update({"font.size": 11, "axes.titlesize": 11, "axes.labelsize": 10,
                         "xtick.labelsize": 9, "ytick.labelsize": 9})
    fig = plt.figure(figsize=(7.2, 5.8))
    gs = fig.add_gridspec(3, 1, height_ratios=[1, 0.32, 0.05], hspace=0.45,
                          left=0.1, right=0.97, top=0.94, bottom=0.09)
    ax = fig.add_subplot(gs[0])
    tx = fig.add_subplot(gs[1])
    cax = fig.add_subplot(gs[2])
    norm = TwoSlopeNorm(vmin=-100, vcenter=0, vmax=200)
    ax.pcolormesh(LON_EDGES, LAT_EDGES, np.zeros((71, 73)), cmap=ListedColormap([LIGHT]),
                  shading="flat", zorder=0)
    mesh = ax.pcolormesh(LON_EDGES, LAT_EDGES, np.ma.masked_all((71, 73)), cmap="RdBu_r",
                         norm=norm, shading="flat", zorder=1)
    map_axes(ax, coast, 9)
    sun = ax.scatter([0], [0], marker="o", s=60, facecolor="#FFD23F", edgecolor=DARK,
                     lw=0.8, zorder=4)
    title = ax.set_title("")
    tz = [x[0] for x in dst]
    tx.plot(tz, [x[1] for x in dst], color=DARK, lw=1.2)
    tx.set_ylabel("Dst (nT)")
    tx.xaxis.set_major_locator(mdates.DayLocator())
    tx.xaxis.set_major_formatter(mdates.DateFormatter("%d %b"))
    cursor = tx.axvline(ozet[0][0], color=POS, lw=1.5)
    cb = fig.colorbar(mesh, cax=cax, orientation="horizontal", extend="max")
    cb.set_ticks([-100, -50, 0, 50, 100, 150, 200])
    cb.set_label("dTEC of anomalous cells (% of baseline); grey = not anomalous; "
                 "yellow dot = subsolar point", fontsize=9)

    def draw(i):
        ep, p, n = ozet[i]
        g = grids.get(ep, np.full((71, 72), np.nan))
        mesh.set_array(np.ma.masked_invalid(wrap(g)).ravel())
        sun.set_offsets([subsolar(ep)])
        cursor.set_xdata([ep, ep])
        title.set_text(f"{NAME[mid_id]}  {ep:%d %b %Y %H:%M} UT   positive {p or 0:4.1f}%   "
                       f"negative {n or 0:4.1f}% of the globe")
        return mesh, sun, cursor, title

    anim_obj = FuncAnimation(fig, draw, frames=len(ozet), blit=False)
    path = out / "storm_animation.gif"
    anim_obj.save(path, writer=PillowWriter(fps=fps), dpi=80)
    plt.close(fig)
    print(f"  {path.name}  ({len(ozet)} frames, {path.stat().st_size / 1e6:.1f} MB)")


LABEL_OFFSETS = [(-8, 10, "right"), (-8, -12, "right"), (8, 10, "left"), (8, -12, "left"),
                 (-8, 26, "right"), (-8, -28, "right"), (8, 26, "left"), (8, -28, "left"),
                 (-10, 44, "right"), (10, 44, "left"), (-10, -46, "right"), (10, -46, "left"),
                 (-30, 60, "right"), (30, 60, "left"), (-30, 78, "right"), (-30, -66, "right")]


def place_labels(ax, items, fontsize):
    """Store labels on the axes; relabel() places them once the layout is final."""
    ax._fp_items = (items, fontsize)


def relabel(ax):
    """Greedy label placement: first candidate offset whose box stays inside the axes and
    clear of earlier labels and of the plotted points."""
    items, fontsize = getattr(ax, "_fp_items", ([], 8))
    fig = ax.figure
    fig.canvas.draw()
    rend = fig.canvas.get_renderer()
    axbox = ax.get_window_extent(rend)
    pts = np.vstack([c.get_offsets() for c in ax.collections if len(c.get_offsets())]) \
        if ax.collections else np.empty((0, 2))
    pts_disp = ax.transData.transform(pts) if len(pts) else pts
    taken = []
    for x, y, text in items:
        best = None
        k = max(1.0, fontsize / 7.0)          # offsets grow with the text size
        for dx, dy, ha in LABEL_OFFSETS:
            ann = ax.annotate(text, (x, y), xytext=(dx * k, dy * k), textcoords="offset points",
                              ha=ha, va="center", fontsize=fontsize, color=DARK, zorder=5,
                              bbox=dict(boxstyle="round,pad=0.15", fc="white", ec="none", alpha=0.85),
                              arrowprops=dict(arrowstyle="-", color=GREY, lw=0.5))
            bb = ann.get_window_extent(rend).expanded(1.05, 1.15)
            inside = (bb.x0 >= axbox.x0 and bb.x1 <= axbox.x1 and bb.y0 >= axbox.y0 and bb.y1 <= axbox.y1)
            clash = any(bb.overlaps(o) for o in taken)
            hits = int(((pts_disp[:, 0] > bb.x0) & (pts_disp[:, 0] < bb.x1) &
                        (pts_disp[:, 1] > bb.y0) & (pts_disp[:, 1] < bb.y1)).sum()) if len(pts_disp) else 0
            score = (not inside) * 100 + clash * 50 + hits
            if best is None or score < best[0]:
                if best is not None:
                    best[1].remove()
                best = (score, ann, bb)
            else:
                ann.remove()
            if score == 0:
                break
        taken.append(best[2])


def spearman(x, y):
    """Spearman rank correlation with average ranks for ties (no scipy needed)."""
    def ranks(a):
        a = np.asarray(a, float)
        order = np.argsort(a, kind="mergesort")
        r = np.empty(len(a))
        r[order] = np.arange(1, len(a) + 1)
        for v in np.unique(a):
            m = a == v
            if m.sum() > 1:
                r[m] = r[m].mean()
        return r
    rx, ry = ranks(x), ranks(y)
    if rx.std() == 0 or ry.std() == 0:
        return float("nan")
    return float(np.corrcoef(rx, ry)[0, 1])


def spearman_p(x, y, n_perm=5000, seed=42):
    """Two-sided permutation p-value of Spearman's rho (shuffles y)."""
    x, y = np.asarray(x, float), np.asarray(y, float)
    rho = spearman(x, y)
    if not np.isfinite(rho):
        return float("nan")
    rng = np.random.default_rng(seed)
    hits = sum(abs(spearman(x, rng.permutation(y))) >= abs(rho) - 1e-12 for _ in range(n_perm))
    return (hits + 1) / (n_perm + 1)


def fig_storm_footprints(conn, out, width, sizes, mid_id):
    """Largest positive / negative event area against minimum Dst, all storms."""
    base, mid, small = sizes
    with conn.cursor() as cur:
        cur.execute("""
            SELECT f.olay_id, f.min_zaman, f.min_dst, f.sinif, o.merkez_id,
                   coalesce(max(o.max_alan_km2) FILTER (WHERE o.isaret = 1), 0) / 1e6,
                   coalesce(max(o.max_alan_km2) FILTER (WHERE o.isaret = -1), 0) / 1e6
            FROM firtina_olay f
            CROSS JOIN (VALUES (1), (2)) m(merkez_id)
            LEFT JOIN anomali_olay o
              ON o.firtina_olay_id = f.olay_id AND o.merkez_id = m.merkez_id
            WHERE f.min_zaman BETWEEN (SELECT min(epok) FROM anomali_ozet)
                                  AND (SELECT max(epok) FROM anomali_ozet)
            GROUP BY f.olay_id, f.min_zaman, f.min_dst, f.sinif, m.merkez_id, o.merkez_id
            ORDER BY f.min_zaman""")
        rows = cur.fetchall()
    # one row per storm and centre (o.merkez_id is NULL when a storm has no event)
    data = {}
    for oid, t, dst, cls, om, pos, neg in rows:
        key = (oid, om)
        if om is None:
            continue
        data[key] = (t, dst, cls, pos, neg)
    storms = {}
    for oid, t, dst, cls, om, pos, neg in rows:
        storms.setdefault(oid, (t, dst, cls))
    if not storms:
        print("  storm footprints: no storms, skipped")
        return

    def series(centre):
        t, dst, cls, pos, neg = [], [], [], [], []
        for oid, (tt, dd, cc) in storms.items():
            p, n = data.get((oid, centre), (tt, dd, cc, 0.0, 0.0))[3:]
            t.append(tt); dst.append(dd); cls.append(cc); pos.append(p); neg.append(n)
        return np.array(t), np.array(dst, float), np.array(cls), np.array(pos), np.array(neg)

    # correlations and a CSV for the report
    res_dir = HERE / "results"
    res_dir.mkdir(exist_ok=True)
    lines = ["merkez,isaret,firtinalar,n,spearman_rho,p_permutasyon"]
    print("  Spearman rho, |min Dst| vs largest event area:")
    for centre in (1, 2):
        t, dst, cls, pos, neg = series(centre)
        for lab, vals in (("pozitif", pos), ("negatif", neg)):
            for sub, m in (("tum", np.ones(len(dst), bool)), ("siddetli", cls == "siddetli")):
                rho = spearman(-dst[m], vals[m])
                pv = spearman_p(-dst[m], vals[m], n_perm=2000)
                lines.append(f"{NAME[centre]},{lab},{sub},{int(m.sum())},{rho:.3f},{pv:.4f}")
                print(f"    {NAME[centre]:4s} {lab:8s} {sub:8s} n={int(m.sum()):3d}  "
                      f"rho={rho:+.2f}  p={pv:.4f}")
    t, dst, cls, pos, neg = series(1)
    with open(res_dir / "storm_footprints.csv", "w", encoding="utf-8") as fh:
        fh.write("firtina_min_zaman_utc,min_dst_nt,sinif,code_poz_max_mkm2,code_neg_max_mkm2,"
                 "esa_poz_max_mkm2,esa_neg_max_mkm2\n")
        te, de, ce, pe, ne = series(2)
        for i in range(len(t)):
            fh.write(f"{t[i]:%Y-%m-%d %H:%M},{dst[i]:.0f},{cls[i]},{pos[i]:.1f},{neg[i]:.1f},"
                     f"{pe[i]:.1f},{ne[i]:.1f}\n")
    (res_dir / "storm_footprints_spearman.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("  results/storm_footprints.csv, results/storm_footprints_spearman.csv")

    t, dst, cls, pos, neg = series(mid_id)
    sev = cls == "siddetli"
    fig, axes = plt.subplots(1, 2, figsize=(width, width * 0.6), sharey=True)
    ms_big, ms_small = (30, 12) if base < 12 else (110, 45)
    ymax = max(pos.max(), neg.max(), 1.0) * 1.12
    for ax, vals, col, lab in ((axes[0], neg, NEG, "Negative"), (axes[1], pos, POS, "Positive")):
        ax.scatter(dst[~sev], vals[~sev], s=ms_small, color="#BBBBBB", lw=0, zorder=2,
                   label=f"moderate storms ({int((~sev).sum())})")
        ax.scatter(dst[sev], vals[sev], s=ms_big, color=col, edgecolor=DARK, lw=0.5, zorder=3,
                   label=f"severe storms ({int(sev.sum())})")
        ax.axvline(-100, color=GREY, lw=0.6, ls="--", zorder=1)
        rho_all = spearman(-dst, vals)
        rho_sev = spearman(-dst[sev], vals[sev])
        ax.set_title(f"{lab} events\nρ = {rho_all:.2f} all, {rho_sev:.2f} severe".replace("-", "−"))
        ax.set_xlim(-40, dst.min() - 12)
        ax.set_ylim(0, ymax)
        # label the strongest storm and the storms with the largest negative and positive
        # footprint (the same storms in both panels, so the two can be compared)
        idx = sorted({int(np.argmin(dst)), int(np.argmax(neg)), int(np.argmax(pos))},
                     key=lambda j: -vals[j])
        place_labels(ax, [(dst[i], vals[i], f"{t[i]:%d %b %Y}") for i in idx], small)
        ax.set_xlabel("Minimum Dst of the storm (nT)")
    axes[0].set_ylabel("Largest event area\n(million km²; globe = 510)")
    h, lab = [], []
    for ax in axes:
        hh, ll = ax.get_legend_handles_labels()
        h += hh; lab += ll
    # one legend for both panels: grey = moderate, coloured = severe (negative / positive)
    fig.legend([h[0], h[1], h[3]], [lab[0], "severe, negative", "severe, positive"],
               loc="upper left", ncol=3, bbox_to_anchor=(0.0, 0.945), handletextpad=0.2,
               columnspacing=1.0)
    fig.suptitle(f"Storm strength and the size of the ionospheric response "
                 f"({NAME[mid_id]}, {len(dst)} storms)", x=0.01, y=0.995, ha="left", fontsize=base)
    fig.tight_layout(rect=(0, 0, 1, 0.885), w_pad=1.2)
    for ax in axes:          # labels were placed before tight_layout moved the axes
        relabel(ax)
    save(fig, out, "storm_footprints.png")


# ---------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--format", choices=["report", "slide"], default="report")
    ap.add_argument("--out", default=None, help="output folder (default: figures/ or figures_slide/ next to this script)")
    ap.add_argument("--merkez", choices=sorted(MERKEZ_ID), default="codg",
                    help="centre for single-centre figures (default codg)")
    ap.add_argument("--storm-start", default="2015-03-15", help="storm window start, UTC date")
    ap.add_argument("--storm-end", default="2015-03-22", help="storm window end (exclusive)")
    ap.add_argument("--coast", default=str(HERE / "data" / "ne_110m_coastline.geojson"))
    ap.add_argument("--static-only", action="store_true", help="only figures that need no database")
    ap.add_argument("--animate", action="store_true", help="also write storm_animation.gif")
    ap.add_argument("--only", nargs="+", default=None,
                    help="draw only these figures, e.g. --only footprints (names: pipeline benchmark "
                         "variants storm_class overview timeseries maps frequency footprints animation)")
    ap.add_argument("--anim-step", type=int, default=2, help="use every n-th epoch in the GIF (default 2)")
    ap.add_argument("--anim-fps", type=int, default=6, help="GIF frames per second (default 6)")
    ap.add_argument("--dbname", default="ionosfer")
    ap.add_argument("--host", default="localhost")
    ap.add_argument("--port", default="5432")
    ap.add_argument("--user", default="postgres")
    args = ap.parse_args()

    width, sizes = style(args.format)
    out = Path(args.out) if args.out else HERE / ("figures" if args.format == "report"
                                                         else "figures_slide")
    out.mkdir(parents=True, exist_ok=True)
    print(f"Figures -> {out}")

    want = (lambda name: args.only is None or name in args.only)
    if want("pipeline"):
        fig_pipeline(out, width, sizes)
    if want("benchmark"):
        fig_benchmark(out, width, sizes)
    if want("variants"):
        fig_variant_scan(out, width, sizes)
    if want("storm_class"):
        fig_storm_class(out, width, sizes)
    if args.static_only:
        return

    import psycopg
    start = datetime.fromisoformat(args.storm_start).replace(tzinfo=timezone.utc)
    end = datetime.fromisoformat(args.storm_end).replace(tzinfo=timezone.utc)
    mid_id = MERKEZ_ID[args.merkez]
    coast = load_coast(Path(args.coast))
    with psycopg.connect(dbname=args.dbname, host=args.host, port=args.port,
                         user=args.user) as conn:
        conn.execute("SET TIME ZONE 'UTC'")
        if want("overview"):
            fig_overview(conn, out, width, sizes, mid_id)
        if want("timeseries"):
            fig_storm_timeseries(conn, out, width, sizes, start, end)
        if want("maps"):
            fig_storm_maps(conn, out, width, sizes, start, end, mid_id, coast)
        if want("frequency"):
            fig_storm_frequency(conn, out, width, sizes, mid_id, coast)
        if want("footprints"):
            fig_storm_footprints(conn, out, width, sizes, mid_id)
        if args.animate or (args.only and "animation" in args.only):
            fig_animation(conn, out, start, end, mid_id, coast, args.anim_step, args.anim_fps)
    print("Done.")


if __name__ == "__main__":
    sys.exit(main())
