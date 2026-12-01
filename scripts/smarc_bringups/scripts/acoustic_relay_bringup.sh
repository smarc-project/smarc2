#! /bin/bash
ROBOT_NAME=acoustic_relay
SESSION=${ROBOT_NAME}_bringup
USE_SIM_TIME=False

# waraps_vehicle. The relay does not run the officer.
AGENT_TYPE=subsurface
PULSE_RATE=0.5 # Hz

if [ "$USE_SIM_TIME" = "True" ]; then
    REALSIM=simulation
    LINK_SUFFIX="_gt"
else
    REALSIM=real
    LINK_SUFFIX=""
fi

tmux -2 new-session -d -s $SESSION -n 'acoustic_receiver'

tmux select-window -t $SESSION:0
# LoLo's receiver starts the one driver. SAM listens on that same driver.
tmux send-keys "ros2 launch serial_ping_pkg smarc_pos_receiver_node.launch robot_name:=relay_lolo modem_id:=007 start_driver:=true serial_port:='/dev/ttyUSB0'" C-m
tmux split-window -h -t $SESSION:0.0
tmux select-pane -t $SESSION:0.1
tmux send-keys "ros2 launch serial_ping_pkg smarc_pos_receiver_node.launch robot_name:=relay_sam modem_id:=111 driver_namespace:=relay_lolo" C-m

# one window for sam: left:waraps_agent launch, right: sam_waraps_bridge launch
tmux new-window -t $SESSION:1 -n 'sam'
tmux select-window -t $SESSION:1
tmux split-window -h -t $SESSION:1.0
tmux select-pane -t $SESSION:1.0
# spin the waraps agent
tmux send-keys "ros2 launch waraps_officer waraps_vehicle.launch robot_name:=relay_sam agent_type:=$AGENT_TYPE pulse_rate:=$PULSE_RATE use_sim_time:=$USE_SIM_TIME" C-m
# spin the waraps bridge
tmux select-pane -t $SESSION:1.1
tmux send-keys "ros2 launch str_json_mqtt_bridge waraps_bridge.launch broker_addr:=20.240.40.232 broker_port:=1884 robot_name:=relay_sam domain:=$AGENT_TYPE realsim:=$REALSIM use_sim_time:=$USE_SIM_TIME" C-m

tmux new-window -t $SESSION:2 -n 'lolo'
# one window for lolo: left:waraps_agent launch, right: lolo_waraps_bridge launch
tmux select-window -t $SESSION:2
tmux split-window -h -t $SESSION:2.0
tmux select-pane -t $SESSION:2.0
# spin the waraps agent
tmux send-keys "ros2 launch waraps_officer waraps_vehicle.launch robot_name:=relay_lolo agent_type:=$AGENT_TYPE pulse_rate:=$PULSE_RATE use_sim_time:=$USE_SIM_TIME" C-m
tmux select-pane -t $SESSION:2.1
# spin the waraps bridge
tmux send-keys "ros2 launch str_json_mqtt_bridge waraps_bridge.launch broker_addr:=20.240.40.232 broker_port:=1884 robot_name:=relay_lolo domain:=$AGENT_TYPE realsim:=$REALSIM use_sim_time:=$USE_SIM_TIME" C-m

# Set default window
tmux select-window -t $SESSION:0
tmux -2 attach-session -t $SESSION