import os
import argparse
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
from matplotlib import font_manager


def configure_font():
    candidates = [
        "Yu Gothic",
        "Meiryo",
        "MS Gothic",
        "Hiragino Sans",
        "Noto Sans CJK JP",
        "IPAexGothic",
    ]
    available = {f.name for f in font_manager.fontManager.ttflist}
    for name in candidates:
        if name in available:
            plt.rcParams["font.family"] = name
            plt.rcParams["axes.unicode_minus"] = False
            return True
    plt.rcParams["axes.unicode_minus"] = False
    return False


def find_csv_for_tag(tag):
    for path in (f"research_metrics_{tag}.csv", f"reseach_metrics_{tag}.csv"):
        if os.path.exists(path):
            return path
    return None


def load_datasets(specs):
    datasets = []
    for tag, jp_label, en_label, color in specs:
        csv_path = find_csv_for_tag(tag)
        if csv_path is not None:
            df = pd.read_csv(csv_path)
            datasets.append({
                "tag": tag,
                "jp_label": jp_label,
                "en_label": en_label,
                "color": color,
                "path": csv_path,
                "df": df,
            })
            print(f"[OK] {csv_path} を読み込みました（行数: {len(df)}）")
        else:
            print(f"[SKIP] {tag} に対応する CSV が見つかりません。")
    return datasets


def build_summary_table(datasets):
    records = []
    for item in datasets:
        df = item["df"]
        mean_cum_wait = df["mean_waiting_time_sec"].mean()
        max_cum_wait = df["mean_waiting_time_sec"].max()
        mean_cur_wait = df["mean_current_waiting_sec"].mean()
        mean_speed = df["mean_speed_m_s"].mean()
        total_arrived = df["cumulative_arrived"].iloc[-1] if "cumulative_arrived" in df.columns else np.nan
        sim_duration = df["sim_time"].max()

        records.append({
            "tag": item["tag"],
            "condition": item["en_label"],
            "condition_jp": item["jp_label"],
            "duration_s": round(float(sim_duration), 1),
            "mean_cum_wait_s": round(float(mean_cum_wait), 4),
            "max_cum_wait_s": round(float(max_cum_wait), 4),
            "mean_cur_wait_s": round(float(mean_cur_wait), 4),
            "mean_speed_m_s": round(float(mean_speed), 4),
            "total_arrived": int(total_arrived),
        })

    summary = pd.DataFrame(records)
    if summary.empty:
        return summary

    tls_rows = summary[summary["tag"] == "TLS"]
    ind_rows = summary[summary["tag"] == "AIM_INDEPENDENT"]
    tls_base = tls_rows.iloc[0] if not tls_rows.empty else None
    ind_base = ind_rows.iloc[0] if not ind_rows.empty else None

    def calc_reduction(cur_val, base_val):
        if base_val is not None and pd.notna(base_val) and base_val > 0 and pd.notna(cur_val):
            return round(float((base_val - cur_val) / base_val * 100.0), 2)
        return np.nan

    def calc_gain(cur_val, base_val):
        if base_val is not None and pd.notna(base_val) and base_val > 0 and pd.notna(cur_val):
            return round(float((cur_val - base_val) / base_val * 100.0), 2)
        return np.nan

    summary["wait_red_vs_TLS_%"] = [
        calc_reduction(r["mean_cum_wait_s"], tls_base["mean_cum_wait_s"] if tls_base is not None else np.nan)
        for _, r in summary.iterrows()
    ]
    summary["speed_gain_vs_TLS_%"] = [
        calc_gain(r["mean_speed_m_s"], tls_base["mean_speed_m_s"] if tls_base is not None else np.nan)
        for _, r in summary.iterrows()
    ]
    summary["arrived_gain_vs_TLS_%"] = [
        calc_gain(r["total_arrived"], tls_base["total_arrived"] if tls_base is not None else np.nan)
        for _, r in summary.iterrows()
    ]
    summary["wait_red_vs_IndAIM_%"] = [
        calc_reduction(r["mean_cum_wait_s"], ind_base["mean_cum_wait_s"] if ind_base is not None else np.nan)
        for _, r in summary.iterrows()
    ]
    summary["speed_gain_vs_IndAIM_%"] = [
        calc_gain(r["mean_speed_m_s"], ind_base["mean_speed_m_s"] if ind_base is not None else np.nan)
        for _, r in summary.iterrows()
    ]
    summary["arrived_gain_vs_IndAIM_%"] = [
        calc_gain(r["total_arrived"], ind_base["total_arrived"] if ind_base is not None else np.nan)
        for _, r in summary.iterrows()
    ]
    return summary


def plot_panels(datasets, use_jp, title_jp, title_en, output_path):
    fig, axes = plt.subplots(2, 2, figsize=(13, 8.5))
    fig.suptitle(title_jp if use_jp else title_en, fontsize=14, fontweight="bold")

    panels = [
        (axes[0, 0], "mean_waiting_time_sec",
         "累積待ち時間推移" if use_jp else "Mean Cumulative Waiting Time",
         "待ち時間 (s)" if use_jp else "Waiting Time (s)"),
        (axes[0, 1], "mean_current_waiting_sec",
         "現在待ち時間推移" if use_jp else "Mean Current Waiting Time",
         "現在待ち時間 (s)" if use_jp else "Current Waiting (s)"),
        (axes[1, 0], "mean_speed_m_s",
         "平均走行速度推移" if use_jp else "Mean Vehicle Speed",
         "速度 (m/s)" if use_jp else "Speed (m/s)"),
        (axes[1, 1], "cumulative_arrived",
         "累計到着台数推移" if use_jp else "Cumulative Arrived Vehicles",
         "到着台数 (台)" if use_jp else "Arrived Vehicles"),
    ]

    x_label = "シミュレーション時間 (s)" if use_jp else "Simulation Time (s)"

    for ax, col, p_title, y_label in panels:
        for item in datasets:
            df = item["df"]
            if "sim_time" in df.columns and col in df.columns:
                label = item["jp_label"] if use_jp else item["en_label"]
                ax.plot(df["sim_time"], df[col], label=label, color=item["color"], linewidth=1.4)
        ax.set_title(p_title)
        ax.set_xlabel(x_label)
        ax.set_ylabel(y_label)
        ax.grid(True, linestyle="--", alpha=0.5)
        ax.legend()

    plt.tight_layout(rect=[0, 0, 1, 0.96])
    plt.savefig(output_path, dpi=220)
    plt.close(fig)
    print(f"[OK] グラフを保存しました: {output_path}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out-csv", default="rq2_improvement_summary.csv")
    args = parser.parse_args()

    use_jp = configure_font()

    specs = [
        ("TLS", "従来信号 (TLS)", "TLS (Baseline)", "#d62828"),
        ("AIM_INDEPENDENT", "独立AIM", "Independent AIM", "#1d3557"),
        ("AIM_PROPOSED", "提案AIM", "Proposed AIM", "#2a9d8f"),
    ]

    datasets = load_datasets(specs)
    if not datasets:
        return

    summary_df = build_summary_table(datasets)
    print("\n=== RQ2 比較サマリー＆改善率表（900s統一） ===")
    print(summary_df.to_string(index=False))
    summary_df.to_csv(args.out_csv, index=False, encoding="utf-8-sig")

    # 1. 3条件全体比較グラフ（0〜900s統一）
    plot_panels(
        datasets,
        use_jp=use_jp,
        title_jp="RQ2 比較結果：従来信号(TLS) / 独立AIM / 提案AIM",
        title_en="RQ2 Comparison: TLS vs. Independent AIM vs. Proposed AIM",
        output_path="rq2_comparison_3way.png",
    )

    # 2. AIM同士の拡大比較グラフ（独立AIM vs 提案AIM）
    aim_only = [d for d in datasets if d["tag"] in ("AIM_INDEPENDENT", "AIM_PROPOSED")]
    if len(aim_only) >= 2:
        plot_panels(
            aim_only,
            use_jp=use_jp,
            title_jp="AIM 詳細比較：独立AIM vs 提案AIM（速度平滑化）",
            title_en="AIM Zoomed Comparison: Independent AIM vs. Proposed AIM",
            output_path="rq2_comparison_aim_zoom.png",
        )


if __name__ == "__main__":
    main()