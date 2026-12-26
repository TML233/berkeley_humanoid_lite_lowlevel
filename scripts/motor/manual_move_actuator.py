# Copyright (c) 2025, The Berkeley Humanoid Lite Project Developers.

import math
import select
import sys
import time

from loop_rate_limiters import RateLimiter
import berkeley_humanoid_lite_lowlevel.recoil as recoil


def move_linear(
    bus: recoil.Bus,
    device_id: int,
    start_angle: float,
    target_angle: float,
    duration: float,
    rate: RateLimiter,
    label: str,
) -> float:
    """按线性插值从 start_angle 转动到 target_angle。"""
    print(
        f"[{label}] {math.degrees(start_angle):+.1f}° -> "
        f"{math.degrees(target_angle):+.1f}°（耗时 {duration:.2f} 秒）"
    )

    if duration <= 0.0:
        bus.write_read_pdo_2(device_id, target_angle, 0.0)
        return target_angle

    t_start = time.monotonic()
    last_print = t_start
    last_measured = start_angle

    while True:
        now = time.monotonic()
        alpha = min((now - t_start) / duration, 1.0)
        cmd_angle = start_angle + (target_angle - start_angle) * alpha

        measured_pos, measured_vel = bus.write_read_pdo_2(device_id, cmd_angle, 0.0)
        if measured_pos is not None:
            last_measured = measured_pos

        if now - last_print >= 0.1 or alpha >= 1.0:
            vel_str = f"{measured_vel:+.3f}" if measured_vel is not None else "无响应"
            print(
                f"  目标: {cmd_angle:+.3f} rad ({math.degrees(cmd_angle):+6.1f}°) | "
                f"实测: {last_measured:+.3f} rad ({math.degrees(last_measured):+6.1f}°) | "
                f"速度: {vel_str} rad/s"
            )
            last_print = now

        if alpha >= 1.0:
            break

        rate.sleep()

    return target_angle


def hold_until_enter(
    bus: recoil.Bus,
    device_id: int,
    hold_angle: float,
    rate: RateLimiter,
    prompt: str,
) -> None:
    """保持当前位置并持续发送 PDO2 喂看门狗，直到用户按回车。"""
    print(f"\n>>> {prompt}（当前保持 {math.degrees(hold_angle):+.1f}°，按回车继续）...")
    while True:
        bus.write_read_pdo_2(device_id, hold_angle, 0.0)

        readable, _, _ = select.select([sys.stdin], [], [], 0.0)
        if readable:
            sys.stdin.readline()
            break

        rate.sleep()


def main() -> None:
    args = recoil.util.get_args()
    bus = recoil.Bus(channel=args.channel, bitrate=1000000)
    device_id = args.id

    kp = 0.2
    kd = 0.005
    torque_limit = 0.2

    target_pos_90 = math.radians(90.0)
    target_neg_90 = math.radians(-90.0)

    move_to_target_duration = 1.5  # 转到 +90° / -90° 的耗时（秒）
    return_to_zero_duration = 1.0  # 回到 0° 的耗时（秒，稍快）

    rate = RateLimiter(frequency=200.0)

    try:
        # 切入位置模式前先通过 SDO 读取当前角度，避免初次下发 PDO2 导致抽搐
        initial_pos = bus.read_position_measured_pdo_equivalent(device_id)
        if initial_pos is None:
            print(f"错误：无法通过 SDO 读取设备 {device_id} 的初始角度，已退出。")
            return

        print(f"初始角度 (SDO): {initial_pos:+.3f} rad ({math.degrees(initial_pos):+.1f}°)")

        bus.write_position_kp(device_id, kp)
        bus.write_position_kd(device_id, kd)
        bus.write_torque_limit(device_id, torque_limit)

        bus.set_mode(device_id, recoil.Mode.POSITION)
        bus.feed(device_id)

        # 1. 回到 0°，等回车
        current_cmd = move_linear(
            bus, device_id, initial_pos, 0.0, return_to_zero_duration, rate, "初始 -> 0°"
        )
        hold_until_enter(bus, device_id, current_cmd, rate, "已回到 0°，下一步：转到 +90°")

        # 2. 转到 +90°，等回车
        current_cmd = move_linear(
            bus, device_id, current_cmd, target_pos_90, move_to_target_duration, rate, "0° -> +90°"
        )
        hold_until_enter(bus, device_id, current_cmd, rate, "已到达 +90°，下一步：回到 0°")

        # 3. 回到 0°，等回车
        current_cmd = move_linear(
            bus, device_id, current_cmd, 0.0, return_to_zero_duration, rate, "+90° -> 0°"
        )
        hold_until_enter(bus, device_id, current_cmd, rate, "已回到 0°，下一步：转到 -90°")

        # 4. 转到 -90°，结束退出
        move_linear(
            bus, device_id, current_cmd, target_neg_90, move_to_target_duration, rate, "0° -> -90°"
        )
        print("\n已到达 -90°，测试完成！正在切回 IDLE 模式并退出。")

    except KeyboardInterrupt:
        print("\n检测到 Ctrl+C 中断，正在安全退出。")
    finally:
        bus.set_mode(device_id, recoil.Mode.IDLE)
        bus.stop()


if __name__ == "__main__":
    main()
