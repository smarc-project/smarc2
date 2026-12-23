# Pad landing controller

`PadLandingAS` combines relative-state estimation, the landing FSM and velocity output. For control, it uses XY LQR, vertical PD and pad-motion feedforward.

```text
YOLO → multi-object EKF ─────┐
DJI odometry + TF ──────────┴→ Relative state → FSM → LQR/PD → cmd_vel → DJI captain
```

Inputs are `smarc/odom`, `alars_projection/object_poses_array`, `alars_ekf/status_array` and TF. Relative position/velocity are landing gear minus pad, expressed in map, also positive Z is clearance above the pad.

```text
IDLE → ACQUIRE → ALIGN → DESCEND → FINAL_DESCENT → TOUCHDOWN → LANDED → IDLE
Tracking failure → ABORT_CLIMB → ABORT_HOLD → IDLE
```

During a goal, one timer runs estimation, FSM and control at the model rate (50 Hz for M350), while GAS reports feedback/results at 10 Hz. Without a goal, only debug status is published. To account for the loss of pad detection during final descent and touchdown, bounded prediction advances the pad's XY position while keeping Z constant.

## Run

DJI bringup already starts this node and perception. To launch it separately, with perception and odometry running:

```bash
source /opt/ros/humble/setup.bash
colcon build --symlink-install --packages-up-to pad_landing_controller
source install/setup.bash
ros2 launch pad_landing_controller pad_landing_controller.launch.py \
  robot_name:=M350 use_sim_time:=true
```

Use `use_sim_time:=false` on the real drone. The following command starts the goal in IDLE:

```bash
ros2 action send_goal /M350/alars_land_on_pad smarc_msgs/action/BaseAction \
  '{"goal": {"data": "{\"timeout\": 120.0, \"enable_descent\": true}"}}' --feedback
```

Set `enable_descent` to `false` for alignment only. Also, the goal timeout defaults to `landing_manager.default_timeout`.

## Configuration

Settings are in [landing_params.yaml](config/landing_params.yaml).

| Launch argument | Purpose |
| --- | --- |
| `max_drone_age_s`, `max_pad_age_s` | Maximum source-data ages. |
| `max_prediction_s` | Prediction limit from the last real pad observation. |
| `descent_rate_mps`, `final_descent_rate_mps` | Height-reference descent rates. |
| `max_xy_speed_mps`, `max_down_speed_mps` | Velocity command limits. |
| `turn_off_motors_on_landed` | Request motor shutdown at LANDED (defaults to `true`). |

The discrete model comes from `dji_captain`; override its path with `model_path`. As well, pad height and camera calibration belong to perception.

For tests without motor shutdown, pass `turn_off_motors_on_landed:=false`. Consider that touchdown uses estimated conditions and does not confirm physical contact for now.

## Debug

Status includes FSM state/reason, validity, prediction, relative position/velocity, desired clearance and descent permission. Note that invalid or inactive readings are NaN.

```bash
ros2 topic echo /M350/rviz/pad_landing/status
ros2 topic echo /M350/cmd_vel
```
