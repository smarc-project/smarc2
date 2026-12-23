#! /bin/bash
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$SCRIPT_DIR/tmux_layout.sh"
source "$SCRIPT_DIR/get_ros_msg.sh"


ROBOT_NAME=$1
if [[ -z "$ROBOT_NAME" ]]; then
    echo "You must pass the robot name as the first argument! Pass one of: M350 or FC30"
    echo "This is required to namespace all the ROS2 nodes and topics correctly."
    echo "As well as to set parameters depending on the platform..."
    echo "Exiting."
    exit 1
fi

if [[ "$ROBOT_NAME" != "M350" && "$ROBOT_NAME" != "FC30" ]]; then
    echo "Invalid robot name: $ROBOT_NAME"
    echo "Please pass either M350 or FC30 as the first argument."
    echo "Exiting."
    exit 1
fi

HOME_ABOVE_WATER=$2
if [[ -z "$HOME_ABOVE_WATER" ]]; then
    echo "You must pass the home altitude above water level as the second argument!"
    echo "This is required for the dji_captain node to function properly."
    echo "Exiting."
    exit 1
fi

if ! [[ "$HOME_ABOVE_WATER" =~ ^[0-9]+\.[0-9]+$ ]]; then
    echo "HOME_ABOVE_WATER must be a floating point number! Adding a decimal point for you..."
    HOME_ABOVE_WATER="${HOME_ABOVE_WATER}.0"
    echo "HOME_ABOVE_WATER is set to $HOME_ABOVE_WATER"
fi

NO_CAM=False
for arg in "$@"; do
    if [[ "$arg" == "no_cam" ]]; then
        echo "Camera will be disabled in the dji_captain node. Useful for testing without a camera connected."
        NO_CAM=True
        break
    fi
done

FAKE_PSDK=False
for arg in "$@"; do
    if [[ "$arg" == "fake_psdk" ]]; then
        echo "A fake version of PSDK will be launched. Useful for testing without a drone connected."
        FAKE_PSDK=True
        break
    fi
done


if [[ "$(whoami)" == *"alars"* ]]; then
    USE_SIM_TIME=False
    CAM_CALIBRATION_FILE="z1_720p_cam_params.yaml"
else
    USE_SIM_TIME=True
    CAM_CALIBRATION_FILE="sim_1080p_cam_params.yaml"
fi


TESTING_MODE=False
for arg in "$@"; do
    if [[ "$arg" == "testing" ]]; then
        echo "Testing mode enabled!"
        TESTING_MODE=True
        FAKE_PSDK=True
        NO_CAM=True
        # use realtime, so we dont have to publish a clock in testing...
        USE_SIM_TIME=False
        break
    fi
done


SESSION=${ROBOT_NAME}_bringup

# check if there is already a tmux session with this name
if tmux has-session -t $SESSION 2>/dev/null; then
    echo "There is already a tmux session named $SESSION."
    echo "Please close it before launching this script."
    echo "Exiting."
    exit 1
fi




########
# PARAMS
########
if [[ $ROBOT_NAME == "M350" ]]; then
    AUV_WEIGHT_KG=2.0
    MAX_LOAD_KG="7.0"
    MIN_ALTITUDE_ABOVE_WATER="1.5"
elif [[ $ROBOT_NAME == "FC30" ]]; then
    AUV_WEIGHT_KG=13.0
    MAX_LOAD_KG="30.0"
    MIN_ALTITUDE_ABOVE_WATER="3.0"
fi
AUV_BUOY_LINE_LENGTH=5.0
HOOK_LINE_LENGTH=10.0
# fake-sam measurements
AUV_LENGTH_M=1.3
AUV_WIDTH_M=0.16
# micro-sam measurements
# AUV_LENGTH_M=0.0124
# AUV_WIDTH_M=0.0013

EKF_STALENESS_SECONDS=3.0 # how old do we consider the ekf estimate usable
ALARS_RECOVER_SETPOINT_TOLERANCE=0.2 
OFFICER_TASK_LIVELINESS_TIMEOUT=10.0 # Grace period before the officer drops a stale action server from the available task list.


# TOPICS
ros_constants dji_topics dji_msgs Topics
ros_constants smarc_topics smarc_msgs Topics


# create a tmux session with a name
tmux -2 new-session -d -x 220 -y 60 -s "$SESSION"


# create a bunch of windows. These are the "tabs" you'll
# see at the bottom green line.
# C-b <NUM> will change to the tab.
# default window is 0

############
# 1 Captains
############
CAPTAIN_CMD="ros2 launch dji_captain alars_captain.launch \
    robot_name:=$ROBOT_NAME \
    use_sim_time:=$USE_SIM_TIME \
    home_altitude_above_water:=$HOME_ABOVE_WATER \
    max_load_kg:=$MAX_LOAD_KG \
    min_altitude_above_water:=$MIN_ALTITUDE_ABOVE_WATER \
    rope_length:=$HOOK_LINE_LENGTH"
CAPTAIN_STATUS_CMD="ros2 topic echo /$ROBOT_NAME/${dji_topics[CAPTAIN_STATUS_STR_TOPIC]} std_msgs/msg/String --field data"
SERVICE_CALLER_CMD="ros2 run dji_captain service_caller --ros-args -r __ns:=/$ROBOT_NAME -p use_sim_time:=$USE_SIM_TIME -p robot_name:=$ROBOT_NAME"
ALARS_SERVICES_CMD="ros2 launch dji_captain alars_services.launch.py robot_name:=$ROBOT_NAME use_sim_time:=$USE_SIM_TIME"
    

tmux_make_layout "$SESSION" Captains "
row(
    2:var(CAPTAIN_CMD),
    3:var(CAPTAIN_STATUS_CMD),
    2:col(
        var(SERVICE_CALLER_CMD),
        var(ALARS_SERVICES_CMD)
    )
)" 



############
# 2 Basic Drone Action Servers
############
ALARS_MOVE_TO_CMD="ros2 run alars alars_move_to_action_server --ros-args -r __ns:=/$ROBOT_NAME \
-p robot_name:=$ROBOT_NAME \
-p use_sim_time:=$USE_SIM_TIME"

ALARS_SEARCH_CMD="ros2 run alars alars_search_action_server --ros-args -r __ns:=/$ROBOT_NAME \
-p robot_name:=$ROBOT_NAME \
-p use_sim_time:=$USE_SIM_TIME \
-p setpoint_threshold:=0.5 \
-p spiral_arm_distance:=2.0 \
-p min_setpoint_distance_to_drone:=1.0 \
-p detection_freshness_threshold:=1.0"


ALARS_FOLLOW_AUV_CMD="ros2 run alars alars_follow_auv_action_server --ros-args -r __ns:=/$ROBOT_NAME \
-p robot_name:=$ROBOT_NAME \
-p use_sim_time:=$USE_SIM_TIME \
-p detection_freshness_threshold:=$EKF_STALENESS_SECONDS"

tmux_make_layout "$SESSION" DroneActions "
col(
    var(ALARS_MOVE_TO_CMD),
    var(ALARS_SEARCH_CMD),
    var(ALARS_FOLLOW_AUV_CMD)
)"


############
# 3 Experimental Stuff
############
LOADCELL_FORCE_ESTIM_CMD="ros2 launch alars_rope_estimation rope_estim.launch.py \
use_sim_time:=$USE_SIM_TIME \
robot_name:=$ROBOT_NAME\
"
BALLOON_MODE_AS_CMD="ros2 run alars alars_balloon_mode_action_server --ros-args -r __ns:=/$ROBOT_NAME \
-p robot_name:=$ROBOT_NAME \
-p use_sim_time:=$USE_SIM_TIME \
"
BALLOON_MODE_RUN_CMD="ros2 action send_goal /$ROBOT_NAME/alars_balloon_mode smarc_msgs/action/BaseAction '{\"goal\": {\"data\": \"{\\\"a\\\": 1}\"}}'"
BALLOON_MODE_RUN_CMD="read -n1 -p \"Press any key to start balloon mode\" && $BALLOON_MODE_RUN_CMD"

# Here just for testing
# Pad landing params
LANDING_TURN_OFF_MOTORS='false' # Maybe only for sim
LANDING_ENABLE_DESCENT='true'

PAD_LANDING_CMD="ros2 launch pad_landing_controller pad_landing_controller.launch.py \
robot_name:=$ROBOT_NAME \
use_sim_time:=$USE_SIM_TIME \
turn_off_motors_on_landed:=$LANDING_TURN_OFF_MOTORS"

PAD_LANDING_RUN_CMD="ros2 action send_goal /$ROBOT_NAME/alars_land_on_pad smarc_msgs/action/BaseAction '{\"goal\": {\"data\": \"{\\\"timeout\\\": 120.0, \\\"enable_descent\\\": $LANDING_ENABLE_DESCENT}\"}}' --feedback"
PAD_LANDING_RUN_CMD="read -n1 -p \"Press any key to land\" && $PAD_LANDING_RUN_CMD" 

tmux_make_layout "$SESSION" Experimental "
row(
    var(LOADCELL_FORCE_ESTIM_CMD),
    col(
        3:var(BALLOON_MODE_AS_CMD),
        1:var(BALLOON_MODE_RUN_CMD)
    ),
    col(
        2:var(PAD_LANDING_CMD),
        2:var(PAD_LANDING_RUN_CMD)
    )
)"


# No more hook!
# if [[ $USE_SIM_TIME = "True" ]]; then
#     ALARS_RECOVER_SETPOINT_TOLERANCE=0.25
# fi
# ALARS_RECOVER_CMD="ros2 run alars alars_recover_action_server --ros-args -r __ns:=/$ROBOT_NAME \
# -p robot_name:=$ROBOT_NAME \
# -p use_sim_time:=$USE_SIM_TIME \
# -p setpoint_tolerance:=$ALARS_RECOVER_SETPOINT_TOLERANCE \
# -p max_rope_length:=$AUV_BUOY_LINE_LENGTH \
# -p max_auv_age:=5.0 \
# -p max_buoy_age:=5.0"

# ESTIMATE_LENGTH_AND_DAMPING_CMD="ros2 launch alars estimate_length_and_damping_node_launch.py \
# robot_name:=$ROBOT_NAME \
# use_sim_time:=$USE_SIM_TIME"

# HOOK_KF_CMD="ros2 launch sway_controller hook_kalman_filter_node_launch.py \
# robot_name:=$ROBOT_NAME \
# use_sim_time:=$USE_SIM_TIME \
# camera_calibration_file:=$CAM_CALIBRATION_FILE"

# PAD_LANDING_CMD="ros2 launch pad_landing_controller pad_landing_controller.launch.py \
# robot_name:=$ROBOT_NAME \
# use_sim_time:=$USE_SIM_TIME"

# ENABLE_LQG=False flies the ZVD feedforward OPEN LOOP - the known-good
# baseline, and the A/B test for whether the feedback helps. The first
# closed-loop flight (2026-07-26) diverged, so start here when in doubt:
#   ENABLE_LQG=False ./dji_bringup2.sh M350 5.0
# ENABLE_LQG=${ENABLE_LQG:-True}
# ALARS_MOVE_TO_DAMPED_CMD="ros2 launch alars alars_move_to_damped_server_launch.py \
# robot_name:=$ROBOT_NAME \
# use_sim_time:=$USE_SIM_TIME \
# enable_lqg:=$ENABLE_LQG"

# tmux_make_layout "$SESSION" Experimental "
# col(
#     row(
#         var(ALARS_MOVE_TO_DAMPED_CMD)
#         var(ESTIMATE_LENGTH_AND_DAMPING_CMD),
#         var(HOOK_KF_CMD),
#     ),
#     var(PAD_LANDING_CMD)
# )"

# Now that ALARS is done, we will likely never use the alars bt
# ALARS_BT_CMD="ros2 run alars alars_bt --ros-args -r __ns:=/$ROBOT_NAME \
# -p robot_name:=$ROBOT_NAME \
# -p use_sim_time:=$USE_SIM_TIME \
# -p loaded_weight_kg:=$AUV_WEIGHT_KG \
# -p max_detection_age:=15.0"

# ALARS_BT_STATUS_CMD="ros2 topic echo ${ROBOT_NAME}/${dji_topics[ALARS_BT_STATUS_STR_TOPIC]} std_msgs/msg/String --field data"

# This was fun for a demo, but unlikely to be useful for a long while...
# ALARS_PING_SEARCH_CMD="ros2 run alars alars_ping_search_action_server --ros-args -r __ns:=/$ROBOT_NAME \
# -p robot_name:=$ROBOT_NAME \
# -p use_sim_time:=$USE_SIM_TIME"

# SUCCOR_CMD="ros2 run serial_ping_pkg modem_ping_estimator_node --ros-args \
# -r __ns:=/$ROBOT_NAME \
# -p use_sim_time:=$USE_SIM_TIME \
# -p serial.port:=/dev/succorfish \
# -p serial.baudrate:=9600 \
# -p topics.own_latlon_topic:=/${ROBOT_NAME}/${smarc_topics[POS_LATLON_TOPIC]} \
# -p topics.own_depth_topic:=/${ROBOT_NAME}/${dji_topics[HOOK_DEPTH_TOPIC]} \
# -p teensy.own_modem_id:=\\'222\\' \
# -p topics.geopoint_topic:=/${ROBOT_NAME}/${dji_topics[SUCCOR_ESTIMATE_TOPIC]} \
# -p topics.marker_topic:=/${ROBOT_NAME}/rviz/succorfish_marker \
# -p topics.map_frame:=${ROBOT_NAME}/map"
# TODO these would better live in a py launchfile...

# tmux_make_layout "$SESSION" BTs "
# row(
#     col(
#         var(VEHICLE_CMD),
#         var(OFFICER_CMD)
#     ),
#     col(3:var(ALARS_BT_CMD), 1:var(ALARS_BT_STATUS_CMD)),
#     col(3:var(ALARS_PING_SEARCH_CMD), 1:var(SUCCOR_CMD))
# )"




############
# 4 Camera and detection
############
if [[ "$NO_CAM" == "True" ]]; then
    YOLO_CMD="echo 'Camera disabled, not launching YOLO detector'"
    PROJECTION_CMD="echo 'Camera disabled, not launching projection node'"
else
    YOLO_DEVICE="cuda:0"

    YOLO_MODEL="yolo_model_4cls_august.pt" # Options: alars_labeling_training/trained_models
    PROJECTION_EKF_CONFIG="object_estimation.yaml" # Config file to edit each object's parameters for the EKF 
    LANDING_PAD_HEIGHT=${LANDING_PAD_HEIGHT:-1.88} # Nominal pad Z in the map frame [m].

    if [[ $USE_SIM_TIME = "True" ]]; then
        YOLO_DEVICE="cpu" # In case you have GPU, might be better to use "cuda:0" for the landing on pad.
    fi

    YOLO_CMD="ros2 launch yolo_bringup yolocustom.launch.py \
    robot_name:=$ROBOT_NAME \
    model_package:=alars_labeling_training \
    model_subdir:=trained_models \
    model_file:=$YOLO_MODEL \
    device:=$YOLO_DEVICE \
    threshold:=0.5 \
    enable:=True \
    input_image_topic:=/$ROBOT_NAME/${dji_topics[GIMBAL_CAMERA_RAW_TOPIC]} \
    "

    PROJECTION_CMD="ros2 launch auv_state_estimation multi_ekf_launch.py \
    robot_name:=$ROBOT_NAME \
    use_sim_time:=$USE_SIM_TIME \
    camera_calibration_file:=$CAM_CALIBRATION_FILE \
    object_config_file:=$PROJECTION_EKF_CONFIG \
    landing_pad_height:=$LANDING_PAD_HEIGHT \
    visualization_enable:=True
    "
fi

tmux_make_layout "$SESSION" YoloProjection "
row(
    var(YOLO_CMD), 
    var(PROJECTION_CMD)
    
)"


############
# 5 Simple actions and services
############
GEOFENCE_CMD="ros2 run smarc_basic geofence_node --ros-args -r __ns:=/$ROBOT_NAME \
-p use_sim_time:=$USE_SIM_TIME \
-p map_frame:=$ROBOT_NAME/map"

HUMAN_LOG_CMD="ros2 run smarc_basic log_action --ros-args -r __ns:=/$ROBOT_NAME -p use_sim_time:=$USE_SIM_TIME"
WAIT_CMD="ros2 run smarc_basic wait_action --ros-args -r __ns:=/$ROBOT_NAME -p use_sim_time:=$USE_SIM_TIME"

tmux_make_layout "$SESSION" SmarcActions "
row(
    var(GEOFENCE_CMD), 
    var(HUMAN_LOG_CMD), 
    var(WAIT_CMD)
)"




############
# 6 Drivers
############
PSDK_CMD="ros2 launch psdk_wrapper wrapper.launch.py namespace:=/$ROBOT_NAME/wrapper"
DISCOVERY_SERVER_CMD="export ZENOH_CONFIG_OVERRIDE='listen/endpoints=[\"tcp/0.0.0.0:7447\"]' && ros2 run rmw_zenoh_cpp rmw_zenohd"

LC_11_NOLOAD=43000.0
LC_11_2900g_LOAD=1487000.0
LC_12_NOLOAD=-107000.0
LC_12_2900g_LOAD=1363109.0
LC_71_NOLOAD=-28000.0
LC_71_2900g_LOAD=1746000.0

NAU_DRIVER1_CMD="ros2 run nau7802_ros2_driver nau7802_ros2_driver --ros-args \
-r __ns:=/$ROBOT_NAME/sensor \
-p i2c_bus:=1 \
-p channel_1.raw_values:=[$LC_11_NOLOAD,$LC_11_2900g_LOAD] \
-p channel_1.kg_values:=[0.0,2.9] \
-p channel_2.raw_values:=[$LC_12_NOLOAD,$LC_12_2900g_LOAD] \
-p channel_2.kg_values:=[0.0,2.9] \
-p settling_samples:=2 \
"
NAU_DRIVER7_CMD="ros2 run nau7802_ros2_driver nau7802_ros2_driver --ros-args \
-r __ns:=/$ROBOT_NAME/sensor \
-p i2c_bus:=7 \
-p channel_1.raw_values:=[$LC_71_NOLOAD,$LC_71_2900g_LOAD] \
-p channel_1.kg_values:=[0.0,2.9] \
-p settling_samples:=2 \
"

GIMBAL_IP=192.168.1.108
GIMBAL_PORT=2332
GSCAM_CONFIG_GIMBAL="rtspsrc location=rtsp://$GIMBAL_IP latency=0 ! \
rtph264depay ! h264parse ! nvv4l2decoder ! nvvidconv ! \
video/x-raw,format=BGRx ! \
videoconvert ! queue max-size-buffers=1 leaky=downstream"
GIMBAL_CAM_TOPIC_NS=gimbal_camera
GIMBAL_CAM_VIDEO_CMD="ros2 run gscam gscam_node --ros-args \
    -p gscam_config:=\"$GSCAM_CONFIG_GIMBAL\" \
    -p frame_id:=z1_optical_frame \
    -p image_encoding:=rgb8 \
    -p sync_sink:=false \
    -p camera.image_raw.enable_pub_plugins:="['image_transport/raw']" \
    -r __ns:=/$ROBOT_NAME/$GIMBAL_CAM_TOPIC_NS"
GIMBAL_CAM_DRIVER_CMD="ros2 launch z1_pro_driver z1_pro_driver_launch.py \
    robot_name:=$ROBOT_NAME \
    camera_ip:=$GIMBAL_IP \
    camera_port:=$GIMBAL_PORT \
    camera_below_base:=True"
GIMBAL_CMD_ACTION_CMD="ros2 launch z1_pro_driver z1_pro_action_launch.py \
    robot_name:=\"$ROBOT_NAME\" \
    use_sim_time:=$USE_SIM_TIME"


if [[ $NO_CAM == "True" ]]; then
    GIMBAL_CAM_VIDEO_CMD="echo 'Camera disabled, not launching gscam node'"
    GIMBAL_CAM_DRIVER_CMD="echo 'Camera disabled, not launching gimbal driver node'"
    GIMBAL_CMD_ACTION_CMD="echo 'Camera disabled, not launching gimbal action server node'"
fi

if [[ $USE_SIM_TIME = "True" ]]; then
    GIMBAL_CAM_VIDEO_CMD="echo 'Gimbal camera not used in sim'"
    GIMBAL_CAM_DRIVER_CMD="echo 'Gimbal driver not used in sim'"
    GIMBAL_CMD_ACTION_CMD="echo 'Gimbal action server not used in sim'"
    PSDK_CMD="echo 'psdk wrapper not used in sim. pass fake_psdk to launch a psdk_faker instead if you want to test without a sim too'"
    DISCOVERY_SERVER_CMD="echo 'zenoh discovery server not used in sim, its nicer to run it manually in a separate terminal and leave it running forever'"
    NAU_DRIVER1_CMD="echo 'nau driver 1 not used in sim'"
    NAU_DRIVER7_CMD="echo 'nau driver 7 not used in sim'"
fi

if [[ $FAKE_PSDK == "True" ]]; then
    PSDK_CMD="ros2 run dji_captain psdk_faker --ros-args -r __ns:=/$ROBOT_NAME -p robot_name:=$ROBOT_NAME -p use_sim_time:=$USE_SIM_TIME"
fi

tmux_make_layout "$SESSION" Drivers "
row(
    col(
        var(DISCOVERY_SERVER_CMD),
        var(PSDK_CMD)
    ),
    col(
        var(NAU_DRIVER1_CMD),
        var(NAU_DRIVER7_CMD)
    ),
    col(
        var(GIMBAL_CAM_DRIVER_CMD),
        var(GIMBAL_CAM_VIDEO_CMD),
        var(GIMBAL_CMD_ACTION_CMD)
    )
)"


############
# MQTT, Rosboard, wara-ps
############
MQTT_ADDR=20.240.40.232
MQTT_PORT=1884
# the mqtt stuff on unity on linux is wonky, so use localhost for that
# a broker will be launched in a tmux pane later.
if [[ "$(uname)" == "Linux" ]]; then
    ON_LINUX=True
else
    ON_LINUX=False
fi
if [[ $ON_LINUX == "True" && $USE_SIM_TIME == "True" ]]; then
    MQTT_ADDR=localhost
    MQTT_PORT=1889
fi
if [[ $USE_SIM_TIME = "True" ]]; then
    REALSIM="simulation"
else
    REALSIM="real"
fi

STR_MQTT_BRIDGE_CMD="ros2 launch str_json_mqtt_bridge waraps_bridge.launch robot_name:=$ROBOT_NAME domain:=air realsim:=$REALSIM broker_addr:=$MQTT_ADDR broker_port:=$MQTT_PORT context:=alars"
ROSBOARD_CMD="ros2 run rosboard rosboard_node --ros-args -r __ns:=/$ROBOT_NAME"

VEHICLE_CMD="ros2 launch waraps_officer waraps_vehicle.launch \
robot_name:=$ROBOT_NAME \
agent_type:=air \
pulse_rate:=2.0 \
use_sim_time:=$USE_SIM_TIME"
OFFICER_CMD="ros2 launch waraps_officer waraps_officer.launch \
robot_name:=$ROBOT_NAME \
pulse_rate:=2.0 \
use_sim_time:=$USE_SIM_TIME \
health_timeout_s:=5.0 \
task_liveliness_timeout:=$OFFICER_TASK_LIVELINESS_TIMEOUT"


tmux_make_layout "$SESSION" ExtComms "
col(
    row(
        var(STR_MQTT_BRIDGE_CMD),
        var(ROSBOARD_CMD)
    ),
    row(
        var(VEHICLE_CMD),
        var(OFFICER_CMD)
    )
)"


############
# optional sim connection
############
if [[ $USE_SIM_TIME = "True" ]]; then
    ROS_TCP_ENDPOINT_CMD="ros2 run ros_tcp_endpoint default_server_endpoint --ros-args -p tcp_ip:=localhost -p tcp_port:=10000"
    MOSQUITTO_CMD="mosquitto -p $MQTT_PORT"
    if [[ $ON_LINUX = "False" ]]; then
        MOSQUITTO_CMD="echo 'No mosquitto broker on non-linux.'"
    fi
    tmux_make_layout "$SESSION" SimConnection "row(var(ROS_TCP_ENDPOINT_CMD), var(MOSQUITTO_CMD))"
fi


if [[ $TESTING_MODE == "False" ]]; then
    tmux -2 attach-session -t "$SESSION"
    tmux set-option -t "$SESSION" mouse on
    tmux select-window -t "$SESSION:Captains"
else
    exit 0    
fi


