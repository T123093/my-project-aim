import os
import argparse
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt


def configure_japanese_font():
    """環境にある日本語のフォントを自動設定"""
    candidates = [
        "Yu Gothic",
        "Meiryo",
        "MS Gothic",
        "Hiragino Sans",
        "Noto Sans CJK JP",
        "IPAexGothic",
    ]
    from matplotlib import font_manager

    available = {f.name for f in font_manager.fontManager.ttflist}
    for font_name in candidates:
        if font_name in available:
            plt.rcParams["font.family"] = font_name
            plt.rcParams["axes.unicode_minus"] = False
            return True
    plt.rcParams["axes.unicode_minus"] = False
    return False


def load_series(series_specs):
    """(tag, jp_label, en_label, color) のリストから存在するCSVを読み込む"""
    loaded = []
    for tag, jp_label, en_label, color in series_specs:
        csv_path = f"research_metrics_{tag}.csv"
        if os.path.exists(csv_path):
            df = pd.read_csv(csv_path)
            loaded.append({
                "tag": tag,
                "jp_label": jp_label,
                "en_label": en_label,
                "color": color,
                "df": df,
            })
        else:
            print(f"[INFO]{csv_path}が見つからないためスキップします。")
    return loaded


def calc_summary(series_list):
    """各手法の主要指標を集計し、基準（全青AIMまたはTLS）に対する改善率を計算"""
    rows = []
    for item in series_list:
        df = item["df"]
        mean_wait = df["mean_waiting_time_sec"].mean() if "mean_waiting_time_sec" in df else np.nan
        max_wait = df["mean_waiting_time_sec"].max() if "mean_waiting_time_sec" in df else np.nan
        mean_cur_wait = df["mean_current_waiting_sec"].mean() if "mean_current_waiting_sec" in df else np.nan
        mean_speed = df["mean_speed_m_s"].mean() if "mean_speed_m_s" in df else np.nan

        if "cumulative_arrived" in df and len(df) > 0:
            total_arrived = df["cumulative_arrived"].iloc[-1]
        elif "arrived_vehicles" in df:
            total_arrived = df["arrived_vehicles"].sum()
        else:
            total_arrived = np.nan

        sim_duration = df["sim_time"].max() if "sim_time" in df else np.nan

        rows.append({
            "tag": item["tag"],
            "label_en": item["en_label"],
            "label_jp": item["jp_label"],
            "duration_sec": round(float(sim_duration), 2) if pd.notna(sim_duration) else np.nan,
            "mean_waiting_sec": round(float(mean_wait), 4) if pd.notna(mean_wait) else np.nan,
            "max_waiting_sec": round(float(max_wait), 4) if pd.notna(max_wait) else np.nan,
            "mean_current_waiting_sec": round(float(mean_cur_wait), 4) if pd.notna(mean_cur_wait) else np.nan,
            "mean_speed_m_s": round(float(mean_speed), 4) if pd.notna(mean_speed) else np.nan,
            "total_arrived": int(total_arrived) if pd.notna(total_arrived) else np.nan,
        })

    summary_df = pd.DataFrame(rows)
    if summary_df.empty:
        return summary_df

    # 改善率の基準：全青AIM（AIM_ALL_GREEN）があればそれを基準、なければ先頭行を基準
    base_candidates = summary_df[summary_df["tag"] == "AIM_ALL_GREEN"]
    base_row = base_candidates.iloc[0] if not base_candidates.empty else summary_df.iloc[0]

    wait_reduction_pct = []
    speed_gain_pct = []
    arrived_gain_pct = []

    for _, r in summary_df.iterrows():
        # 待ち時間は小さいほど改善なので (base - cur) / base * 100
        if pd.notna(base_row["mean_waiting_sec"]) and base_row["mean_waiting_sec"] > 0 and pd.notna(r["mean_waiting_sec"]):
            w_imp = (base_row["mean_waiting_sec"] - r["mean_waiting_sec"]) / base_row["mean_waiting_sec"] * 100.0
            wait_reduction_pct.append(round(float(w_imp), 2))
        else:
            wait_reduction_pct.append(np.nan)

        # 速度・到着台数は大きいほど改善なので (cur - base) / base * 100
        if pd.notna(base_row["mean_speed_m_s"]) and base_row["mean_speed_m_s"] > 0 and pd.notna(r["mean_speed_m_s"]):
            s_imp = (r["mean_speed_m_s"] - base_row["mean_speed_m_s"]) / base_row["mean_speed_m_s"] * 100.0
            speed_gain_pct.append(round(float(s_imp), 2))
        else:
            speed_gain_pct.append(np.nan)

        if pd.notna(base_row["total_arrived"]) and base_row["total_arrived"] > 0 and pd.notna(r["total_arrived"]):
            a_imp = (r["total_arrived"] - base_row["total_arrived"]) / base_row["total_arrived"] * 100.0
            arrived_gain_pct.append(round(float(a_imp), 2))
        else:
            arrived_gain_pct.append(np.nan)

    summary_df["wait_reduction_vs_base_%"] = wait_reduction_pct
    summary_df["speed_gain_vs_base_%"] = speed_gain_pct
    summary_df["arrived_gain_vs_base_%"] = arrived_gain_pct
    return summary_df


def plot_comparisons(series_list, use_jp_font):
    """待ち時間・平均速度・累計到着台数を2x2（または横並び）で描画"""
    fig, axes = plt.subplots(2, 2, figsize=(13, 8))
    fig.suptitle("AIM / TLS Traffic Flow Comparison", fontsize=14)

    # 1. 平均待ち時間（累積ベース）
    ax = axes[0, 0]
    for item in series_list:
        df = item["df"]
        label = item["jp_label"] if use_jp_font else item["en_label"]
        if "sim_time" in df and "mean_waiting_time_sec" in df:
            ax.plot(df["sim_time"], df["mean_waiting_time_sec"], label=label, color=item["color"], linewidth=1.2)
    ax.set_title("Mean Waiting Time")
    ax.set_xlabel("Simulation Time (s)")
    ax.set_ylabel("Waiting Time (s)")
    ax.grid(True, linestyle="--", alpha=0.5)
    ax.legend()

    # 2. 平均現在待ち時間
    ax = axes[0, 1]
    for item in series_list:
        df = item["df"]
        label = item["jp_label"] if use_jp_font else item["en_label"]
        if "sim_time" in df and "mean_current_waiting_sec" in df:
            ax.plot(df["sim_time"], df["mean_current_waiting_sec"], label=label, color=item["color"], linewidth=1.2)
    ax.set_title("Mean Current Waiting Time")
    ax.set_xlabel("Simulation Time (s)")
    ax.set_ylabel("Current Waiting (s)")
    ax.grid(True, linestyle="--", alpha=0.5)
    ax.legend()

    # 3. 平均速度
    ax = axes[1, 0]
    for item in series_list:
        df = item["df"]
        label = item["jp_label"] if use_jp_font else item["en_label"]
        if "sim_time" in df and "mean_speed_m_s" in df:
            ax.plot(df["sim_time"], df["mean_speed_m_s"], label=label, color=item["color"], linewidth=1.2)
    ax.set_title("Mean Vehicle Speed")
    ax.set_xlabel("Simulation Time (s)")
    ax.set_ylabel("Speed (m/s)")
    ax.grid(True, linestyle="--", alpha=0.5)
    ax.legend()

    # 4. 累計到着台数（スループット）
    ax = axes[1, 1]
    for item in series_list:
        df = item["df"]
        label = item["jp_label"] if use_jp_font else item["en_label"]
        if "sim_time" in df and "cumulative_arrived" in df:
            ax.plot(df["sim_time"], df["cumulative_arrived"], label=label, color=item["color"], linewidth=1.2)
    ax.set_title("Cumulative Arrived Vehicles")
    ax.set_xlabel("Simulation Time (s)")
    ax.set_ylabel("Arrived Vehicles")
    ax.grid(True, linestyle="--", alpha=0.5)
    ax.legend()

    plt.tight_layout()
    out_img = "comparison_summary.png"
    plt.savefig(out_img, dpi=200)
    print(f"比較グラフを保存しました: {out_img}")
    plt.show()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--no-show", action="store_true", help="ウィンドウ表示せず画像保存のみ行う場合")
    args = parser.parse_args()

    use_jp = configure_japanese_font()

    # 既存のファイル名タグに合わせて調整可能
    series_specs = [
        ("TLS", "従来信号(TLS)", "TLS (Traffic Light)", "#e63946"),
        ("AIM_ALL_GREEN", "全青AIM", "Baseline AIM (All-Green)", "#457b9d"),
        ("AIM_PROPOSED", "提案AIM(速度平滑化)", "Proposed AIM (Speed Smoothing)", "#2a9d8f"),
        # もし直近の2系列が別タグで出力されている場合はここに追記してください
        ("AIM", "全青AIM", "Baseline AIM", "#e63946"),
        ("AIM_PROPOSED_TEST", "提案AIM(速度平滑化)", "Proposed AIM", "#1d3557"),
    ]

    series_list = load_series(series_specs)
    if not series_list:
        print("比較対象の CSV ファイルが見つかりませんでした。")
        return

    summary_df = calc_summary(series_list)
    print("\n=== 定量比較サマリー ===")
    print(summary_df.to_string(index=False))

    summary_csv = "comparison_summary_metrics.csv"
    summary_df.to_csv(summary_csv, index=False, encoding="utf-8-sig")
    print(f"\n集計CSVを保存しました: {summary_csv}")

    if args.no_show:
        plt.switch_backend("Agg")
    plot_comparisons(series_list, use_jp)


if __name__ == "__main__":
    main()