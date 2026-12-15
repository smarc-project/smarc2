# Everything here is hacky, adhoc topics added over time
# and needs a proper cleanup. They are here so that the cleanup
# is easier later. (and also so another bit of cleanup passes CI)

# core/thruster_rpms_cmd (ThrusterRPMs cmd pub/sub: DivePub, DiveSub, teleop)
string THRUSTER_RPMS_CMD_TOPIC = 'core/thruster_rpms_cmd'

# ctrl/conv convenience topics (ConveniencePub)
string REF_INPUT_TOPIC = 'ctrl/conv/ref_input'
string MPC_PRED_TOPIC = 'ctrl/conv/mpc_pred'
string MPC_PATH_TOPIC = 'ctrl/conv/mpc_path'
string MPC_SPLINE_TOPIC = 'ctrl/conv/mpc_spline'
string MISSION_EVENT_TOPIC = 'ctrl/conv/mission_event'

# planned path/trajectory (sam_path_following PathClient)
string PLANNED_PATH_TOPIC = 'ctrl/conv/planned_path'
string PLANNED_TRAJECTORY_TOPIC = 'ctrl/conv/planned_trajectory'

# mission start trigger (uwgps nachos feed)
string UWGPS_NACHOS_TOPIC = '/sam/uwgps/nachos'

# mqtt-fed mocap hydro point (twin of auv_control_msgs MOCAP_HYDROPOINT)
string MQTT_HULA_POSE_TOPIC = '/mqtt/hula/pose'

# simulation state (SimPub)
string SIM_STATE_TOPIC = 'sim/state'

# sam_path_planning node
string RVIZ_PATH_TOPIC = 'planned_path'  # For Rviz
string PLANNER_CONNECTIONS_TOPIC = '/sam/planner/connections'
string PLANNER_SEARCH_TOPIC = 'search'
