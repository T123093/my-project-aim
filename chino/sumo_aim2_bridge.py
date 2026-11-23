import os
import json
import argparse
from collections import defaultdict
import traci
import pandas as pd
from kafka import KafkaProducer

script_dir = os.path.dirname(os.path.abspath(__file__))
sumocfg_path = os.path.join(script_dir, "chino.sumocfg")


def create_kafka_producer():
    try:
        return KafkaProducer(
            bootstrap_servers=["localhost:9092"],
            value_serializer=lambda v: json.dumps(v).encode("utf-8"),
            request_timeout_ms=5000,
        )
    except Exception as e:
        print(f"Kafka接続スキップ（ローカル計測のみ）: {e}")
        return None


def apply_aim_all_green():
    """全信号機を青状態（'G'）に固定"""
    tls_ids = traci.trafficlight.getIDList()
    applied = 0
    for tls_id in tls_ids:
        try:
            current_state = traci.trafficlight.getRedYellowGreenState(tls_id)
            if current_state:
                traci.trafficlight.setRedYellowGreenState(tls_id, "G" * len(current_state))
            traci.trafficlight.setPhaseDuration(tls_id, 999999.0)
            applied += 1
        except Exception as e:
            print(f"信号機 {tls_id} 設定エラー: {e}")
    return len(tls_ids), applied


def build_tls_approach_edges():
    """信号機（tl）へ流入するエッジ集合を返す"""
    approach_edges = set()
    for tls_id in traci.trafficlight.getIDList():
        try:
            for link_group in traci.trafficlight.getControlledLinks(tls_id):
                for link in link_group:
                    # link[0] は incoming lane ID（例: 'edge123_0'）
                    incoming_lane = link[0]
                    if incoming_lane and not incoming_lane.startswith(":"):
                        edge_id = incoming_lane.rsplit("_", 1)[0]
                        approach_edges.add(edge_id)
        except Exception:
            pass
    return approach_edges


def apply_proposed_aim_speed_control(vehicle_ids, approach_edges, slow_threshold=2.5, approach_dist=100.0):
    """
    ステップ1向けシンプルAIM制御:
    信号交差点手前(approach_dist以内)の車両に対し、エッジの低速車両数に応じて目標速度を調整する。
    """
    edge_slow_counts = defaultdict(int)
    vehicle_info = {}

    for v_id in vehicle_ids:
        try:
            speed = traci.vehicle.getSpeed(v_id)
            road_id = traci.vehicle.getRoadID(v_id)
            lane_pos = traci.vehicle.getLanePosition(v_id)
            lane_id = traci.vehicle.getLaneID(v_id)
            lane_len = traci.lane.getLength(lane_id) if lane_id else 0.0
            dist_to_end = max(0.0, lane_len - lane_pos)

            vehicle_info[v_id] = (speed, road_id, dist_to_end)
            if road_id and not road_id.startswith(":") and speed < slow_threshold:
                edge_slow_counts[road_id] += 1
        except Exception:
            pass

    controlled_count = 0
    for v_id, (speed, road_id, dist_to_end) in vehicle_info.items():
        try:
            if road_id in approach_edges and dist_to_end <= approach_dist:
                slow_on_edge = edge_slow_counts[road_id]
                if slow_on_edge >= 3:
                    target_speed = 6.0
                elif slow_on_edge >= 1:
                    target_speed = 8.5
                else:
                    target_speed = 12.0

                # 現在の速度と大きく乖離しないよう段階的に調整
                next_speed = min(target_speed, max(3.0, speed + 1.5))
                traci.vehicle.setSpeed(v_id, next_speed)
                controlled_count += 1
            else:
                # 制御対象区間外はSUMO本来の速度制御に戻す
                traci.vehicle.setSpeed(v_id, -1)
        except Exception:
            pass

    return controlled_count


def run_aim_simulation(mode="proposed_aim", tag="AIM_PROPOSED", use_gui=False, max_sim_time=None):
    producer = create_kafka_producer()
    sumo_bin = "sumo-gui" if use_gui else "sumo"
    sumocmd = [sumo_bin, "-c", sumocfg_path, "--no-warnings"]

    traci.start(sumocmd)
    delta_t = traci.simulation.getDeltaT()
    total_tls, applied_tls = apply_aim_all_green()
    approach_edges = build_tls_approach_edges() if mode == "proposed_aim" else set()

    print(
        f"AIM開始 [mode={mode}, tag={tag}, bin={sumo_bin}, dt={delta_t}s] "
        f"TLS全青適用: {applied_tls}/{total_tls} | 接近制御対象エッジ: {len(approach_edges)}本"
    )

    step = 0
    metrics_history = []
    custom_waiting_times = {}
    total_arrived = 0

    while traci.simulation.getMinExpectedNumber() > 0:
        traci.simulationStep()
        sim_time = traci.simulation.getTime()
        step += 1

        if max_sim_time is not None and sim_time > max_sim_time:
            break

        if step % 50 == 0:
            apply_aim_all_green()

        vehicle_ids = traci.vehicle.getIDList()
        num_vehicles = len(vehicle_ids)

        if mode == "proposed_aim" and num_vehicles > 0:
            apply_proposed_aim_speed_control(vehicle_ids, approach_edges)

        current_v_set = set(vehicle_ids)
        for finished_v in set(custom_waiting_times.keys()) - current_v_set:
            del custom_waiting_times[finished_v]

        speeds = []
        current_waiting = []
        for v_id in vehicle_ids:
            try:
                speed = traci.vehicle.getSpeed(v_id)
                w_now = traci.vehicle.getWaitingTime(v_id)
                speeds.append(speed)
                current_waiting.append(w_now)

                if v_id not in custom_waiting_times:
                    custom_waiting_times[v_id] = 0.0
                if speed < 2.5:
                    custom_waiting_times[v_id] += delta_t
            except Exception:
                pass

        if num_vehicles > 0 and speeds:
            mean_cum_waiting = sum(custom_waiting_times.get(v_id, 0.0) for v_id in vehicle_ids) / num_vehicles
            mean_cur_waiting = sum(current_waiting) / len(current_waiting)
            mean_speed = sum(speeds) / len(speeds)
        else:
            mean_cum_waiting = 0.0
            mean_cur_waiting = 0.0
            mean_speed = 0.0

        arrived_this_step = traci.simulation.getArrivedNumber()
        total_arrived += arrived_this_step

        metrics_data = {
            "step": step,
            "sim_time": round(sim_time, 3),
            "active_vehicles": num_vehicles,
            "arrived_vehicles": arrived_this_step,
            "cumulative_arrived": total_arrived,
            "mean_waiting_time_sec": round(mean_cum_waiting, 3),
            "mean_current_waiting_sec": round(mean_cur_waiting, 3),
            "mean_speed_m_s": round(mean_speed, 3),
        }
        metrics_history.append(metrics_data)

        if producer:
            topic = "chino-traffic-metrics-aim-proposed" if mode == "proposed_aim" else "chino-traffic-metrics-aim"
            try:
                producer.send(topic, value=metrics_data)
            except Exception as e:
                print(f"Kafka送信エラー: {e}")

        if step % 200 == 0:
            print(
                f"[{tag} Step {step} | t={sim_time:.1f}s] "
                f"在圏:{num_vehicles}台 | 累計到着:{total_arrived}台 | "
                f"累積待:{mean_cum_waiting:.2f}s | 現待:{mean_cur_waiting:.2f}s | 速度:{mean_speed:.2f}m/s"
            )

    traci.close()
    if producer:
        producer.flush()

    df = pd.DataFrame(metrics_history)
    csv_path = f"research_metrics_{tag}.csv"
    xlsx_path = f"research_metrics_{tag}.xlsx"
    df.to_csv(csv_path, index=False, encoding="utf-8-sig")
    df.to_excel(xlsx_path, index=False, engine="openpyxl")
    print(f"出力完了: {csv_path}, {xlsx_path}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["all_green", "proposed_aim"], default="proposed_aim")
    parser.add_argument("--tag", default="AIM_PROPOSED")
    parser.add_argument("--gui", action="store_true")
    parser.add_argument("--max-time", type=float, default=900.0, help="短縮テスト時の最大シミュレーション秒数（全終了まで回す場合は空/大数）")
    args = parser.parse_args()

    run_aim_simulation(
        mode=args.mode,
        tag=args.tag,
        use_gui=args.gui,
        max_sim_time=args.max_time,
    )