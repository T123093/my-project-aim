import os
import json
import argparse
from collections import defaultdict
import traci
import pandas as pd
from kafka import KafkaProducer

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
SUMOCFG_PATH = os.path.join(SCRIPT_DIR, "chino.sumocfg")

SLOW_SPEED_KMH = 15.0
SLOW_THRESHOLD_MS = SLOW_SPEED_KMH / 3.6  # 15 km/h = 4.1667 m/s
DECEL_THRESHOLD_MS2 = -1.0                # 減速判定しきい値 (m/s^2)


def create_kafka_producer(enable_kafka=True):
    if not enable_kafka:
        return None
    try:
        return KafkaProducer(
            bootstrap_servers=["localhost:9092"],
            value_serializer=lambda v: json.dumps(v).encode("utf-8"),
            request_timeout_ms=5000,
        )
    except Exception as e:
        print(f"[INFO] Kafka接続スキップ（ローカル計測のみ）: {e}")
        return None


def apply_all_green():
    """全信号機を青状態（'G'）に固定"""
    tls_ids = traci.trafficlight.getIDList()
    applied = 0
    for tls_id in tls_ids:
        try:
            state = traci.trafficlight.getRedYellowGreenState(tls_id)
            if state:
                traci.trafficlight.setRedYellowGreenState(tls_id, "G" * len(state))
            traci.trafficlight.setPhaseDuration(tls_id, 999999.0)
            applied += 1
        except Exception as e:
            print(f"[WARN] 信号機 {tls_id} 設定エラー: {e}")
    return len(tls_ids), applied


def build_tls_approach_edges():
    """信号機制御交差点へ流入するエッジ集合を構築"""
    approach_edges = set()
    for tls_id in traci.trafficlight.getIDList():
        try:
            for link_group in traci.trafficlight.getControlledLinks(tls_id):
                for link in link_group:
                    incoming_lane = link[0]
                    if incoming_lane and not incoming_lane.startswith(":"):
                        edge_id = incoming_lane.rsplit("_", 1)[0]
                        approach_edges.add(edge_id)
        except Exception:
            pass
    return approach_edges


def apply_proposed_aim_control(
    vehicle_ids,
    approach_edges,
    slow_threshold=SLOW_THRESHOLD_MS,
    approach_dist=100.0,
):
    """
    提案AIM制御:
    信号交差点手前(approach_dist以内)の車両に対し、該当エッジの低速車両数に応じて
    目標速度を段階的に調整し、急減速や滞留拡大を抑える。
    """
    edge_slow_counts = defaultdict(int)
    vehicle_snapshot = {}

    for v_id in vehicle_ids:
        try:
            speed = traci.vehicle.getSpeed(v_id)
            road_id = traci.vehicle.getRoadID(v_id)
            lane_pos = traci.vehicle.getLanePosition(v_id)
            lane_id = traci.vehicle.getLaneID(v_id)
            lane_len = traci.lane.getLength(lane_id) if lane_id else 0.0
            dist_to_end = max(0.0, lane_len - lane_pos)

            vehicle_snapshot[v_id] = (speed, road_id, dist_to_end)
            if road_id and not road_id.startswith(":") and speed < slow_threshold:
                edge_slow_counts[road_id] += 1
        except Exception:
            pass

    controlled_count = 0
    for v_id, (speed, road_id, dist_to_end) in vehicle_snapshot.items():
        try:
            if road_id in approach_edges and dist_to_end <= approach_dist:
                slow_on_edge = edge_slow_counts[road_id]
                if slow_on_edge >= 3:
                    target_speed = 6.0
                elif slow_on_edge >= 1:
                    target_speed = 8.5
                else:
                    target_speed = 12.0

                next_speed = min(target_speed, max(3.0, speed + 1.5))
                traci.vehicle.setSpeed(v_id, next_speed)
                controlled_count += 1
            else:
                traci.vehicle.setSpeed(v_id, -1)
        except Exception:
            pass

    return controlled_count


def run_simulation(
    mode="tls",
    tag=None,
    use_gui=False,
    max_sim_time=900.0,
    enable_kafka=True,
    slow_threshold=SLOW_THRESHOLD_MS,
    decel_threshold=DECEL_THRESHOLD_MS2,
):
    tag = tag or mode.upper()
    producer = create_kafka_producer(enable_kafka=enable_kafka)
    sumo_bin = "sumo-gui" if use_gui else "sumo"
    sumocmd = [sumo_bin, "-c", SUMOCFG_PATH, "--no-warnings"]

    traci.start(sumocmd)
    delta_t = traci.simulation.getDeltaT()

    approach_edges = set()
    if mode in ("independent_aim", "proposed_aim"):
        total_tls, applied_tls = apply_all_green()
        print(f"[{tag}] 全青適用: {applied_tls}/{total_tls}")
    if mode == "proposed_aim":
        approach_edges = build_tls_approach_edges()
        print(f"[{tag}] 接近制御対象エッジ数: {len(approach_edges)} (低速しきい値: {slow_threshold:.2f} m/s)")

    step = 0
    metrics_history = []
    custom_waiting_times = {}
    decel_cum_times = {}
    prev_speeds = {}
    total_arrived = 0
    topic = f"chino-traffic-metrics-{mode}"

    while traci.simulation.getMinExpectedNumber() > 0:
        traci.simulationStep()
        sim_time = traci.simulation.getTime()
        step += 1

        if max_sim_time is not None and max_sim_time > 0 and sim_time > max_sim_time:
            break

        if mode in ("independent_aim", "proposed_aim") and step % 50 == 0:
            apply_all_green()

        vehicle_ids = traci.vehicle.getIDList()
        num_vehicles = len(vehicle_ids)

        controlled_count = 0
        if mode == "proposed_aim" and num_vehicles > 0:
            controlled_count = apply_proposed_aim_control(
                vehicle_ids,
                approach_edges,
                slow_threshold=slow_threshold,
            )

        current_v_set = set(vehicle_ids)
        for finished_v in set(custom_waiting_times.keys()) - current_v_set:
            custom_waiting_times.pop(finished_v, None)
            decel_cum_times.pop(finished_v, None)
            prev_speeds.pop(finished_v, None)

        speeds = []
        current_waiting = []
        slow_vehicles_now = 0
        decel_vehicles_now = 0

        for v_id in vehicle_ids:
            try:
                speed = traci.vehicle.getSpeed(v_id)
                w_now = traci.vehicle.getWaitingTime(v_id)
                speeds.append(speed)
                current_waiting.append(w_now)

                custom_waiting_times.setdefault(v_id, 0.0)
                decel_cum_times.setdefault(v_id, 0.0)

                # 15 km/h (約 4.17 m/s) 未満の累積時間・台数
                if speed < slow_threshold:
                    custom_waiting_times[v_id] += delta_t
                    slow_vehicles_now += 1

                # 直前ステップとの速度差から減速時間・台数をカウント
                if v_id in prev_speeds and delta_t > 0:
                    accel = (speed - prev_speeds[v_id]) / delta_t
                    if accel < decel_threshold:
                        decel_cum_times[v_id] += delta_t
                        decel_vehicles_now += 1

                prev_speeds[v_id] = speed
            except Exception:
                pass

        if num_vehicles > 0 and speeds:
            mean_cum_waiting = sum(custom_waiting_times.get(v_id, 0.0) for v_id in vehicle_ids) / num_vehicles
            mean_decel_cum = sum(decel_cum_times.get(v_id, 0.0) for v_id in vehicle_ids) / num_vehicles
            mean_cur_waiting = sum(current_waiting) / len(current_waiting)
            mean_speed = sum(speeds) / len(speeds)
            slow_ratio_pct = (slow_vehicles_now / num_vehicles) * 100.0
            decel_ratio_pct = (decel_vehicles_now / num_vehicles) * 100.0
        else:
            mean_cum_waiting = 0.0
            mean_decel_cum = 0.0
            mean_cur_waiting = 0.0
            mean_speed = 0.0
            slow_ratio_pct = 0.0
            decel_ratio_pct = 0.0

        arrived_this_step = traci.simulation.getArrivedNumber()
        total_arrived += arrived_this_step

        row = {
            "mode": mode,
            "tag": tag,
            "step": step,
            "sim_time": round(sim_time, 3),
            "active_vehicles": num_vehicles,
            "controlled_vehicles": controlled_count,
            "slow_vehicles": slow_vehicles_now,
            "slow_ratio_pct": round(slow_ratio_pct, 2),
            "decel_vehicles": decel_vehicles_now,
            "decel_ratio_pct": round(decel_ratio_pct, 2),
            "arrived_vehicles": arrived_this_step,
            "cumulative_arrived": total_arrived,
            "mean_waiting_time_sec": round(mean_cum_waiting, 3),
            "mean_decel_time_sec": round(mean_decel_cum, 3),
            "mean_current_waiting_sec": round(mean_cur_waiting, 3),
            "mean_speed_m_s": round(mean_speed, 3),
        }
        metrics_history.append(row)

        if producer:
            try:
                producer.send(topic, value=row)
            except Exception as e:
                print(f"[WARN] Kafka送信エラー: {e}")

        if step % 200 == 0:
            print(
                f"[{tag} Step {step} | t={sim_time:.1f}s] "
                f"在圏:{num_vehicles}台 | 低速(<15km/h):{slow_vehicles_now}台({slow_ratio_pct:.1f}%) | "
                f"減速:{decel_vehicles_now}台 | 累計到着:{total_arrived}台 | "
                f"低速累積:{mean_cum_waiting:.2f}s | 減速累積:{mean_decel_cum:.2f}s | 速度:{mean_speed:.2f}m/s"
            )

    traci.close()
    if producer:
        producer.flush()

    df = pd.DataFrame(metrics_history)
    csv_path = f"research_metrics_{tag}.csv"
    xlsx_path = f"research_metrics_{tag}.xlsx"
    df.to_csv(csv_path, index=False, encoding="utf-8-sig")
    df.to_excel(xlsx_path, index=False, engine="openpyxl")
    print(f"[{tag}] 出力完了: {csv_path}, {xlsx_path}")


def main():
    parser = argparse.ArgumentParser(description="RQ2 比較実験用 SUMO/TraCI 実行スクリプト")
    parser.add_argument("--mode", choices=["tls", "independent_aim", "proposed_aim"], required=True)
    parser.add_argument("--tag", default=None, help="出力ファイル名のサフィックス（未指定時はモード名）")
    parser.add_argument("--gui", action="store_true", help="sumo-gui を起動する")
    parser.add_argument("--max-time", type=float, default=900.0, help="最大シミュレーション秒数（0以下で全終了まで実行）")
    parser.add_argument("--no-kafka", action="store_true", help="Kafka送信を無効化する")
    parser.add_argument("--slow-kmh", type=float, default=15.0, help="低速判定のしきい値 (km/h)")
    parser.add_argument("--decel-threshold", type=float, default=-1.0, help="減速判定の加速度しきい値 (m/s^2)")
    args = parser.parse_args()

    max_time = None if args.max_time <= 0 else args.max_time
    run_simulation(
        mode=args.mode,
        tag=args.tag,
        use_gui=args.gui,
        max_sim_time=max_time,
        enable_kafka=not args.no_kafka,
        slow_threshold=args.slow_kmh / 3.6,
        decel_threshold=args.decel_threshold,
    )


if __name__ == "__main__":
    main()