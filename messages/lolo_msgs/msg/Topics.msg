# This file defines all the topics used on lolo
# The goal is to have a single location that all cpp/py scripts can easily access

# Lolo Abort
string LOLO_ABORT = 'abort'

# PID controllers setpoints. All Float32s. except wp setpoint which is as PointStamped
string WP_SETPOINT = "ctrl/wp_setpoint"
string YAW_SETPOINT = "ctrl/yaw_setpoint"
string YAW_RATE_SETPOINT = "ctrl/yawrate_setpoint"
string YAW_ACTUATION = "ctrl/yaw_actuation"
string ROLL_SETPOINT = "ctrl/roll_setpoint"
string ROLL_RATE_SETPOINT = "ctrl/rollrate_setpoint"
string ROLL_ACTUATION = "ctrl/roll_actuation"
string PITCH_SETPOINT = "ctrl/pitch_setpoint"
string PITCH_RATE_SETPOINT = "ctrl/pitchrate_setpoint"
string PITCH_ACTUATION = "ctrl/pitch_actuation"
# This value is also under smarc_control_msgs, leave it here for convenience?
string DEPTH_SETPOINT = "ctrl/depth_setpoint"
string ALTITUDE_SETPOINT = "ctrl/altitude_setpoint"
string SPEED_SETPOINT = "ctrl/speed_setpoint"
string RPM_SETPOINT = "ctrl/rpm_setpoint"

#Contorl surfaces setpoint. All Float32s.
string RUDDER_CMD = "actuators/rudder_cmd"
string ELEVATOR_CMD = "actuators/elevator_cmd"
string ELEVON_PORT_CMD = "actuators/elevon_port_cmd"
string ELEVON_STBD_CMD = "actuators/elevon_stbd_cmd"

#Contorl surfaces hardware setpoint. used by the captain
string HARDWARE_RUDDER_CMD = "hardware/rudder_cmd"
string HARDWARE_ELEVATOR_CMD = "hardware/elevator_cmd"
string HARDWARE_ELEVON_PORT_CMD = "hardware/elevon_port_cmd"
string HARDWARE_ELEVON_STBD_CMD = "hardware/elevon_stbd_cmd"

#Control surfaces feedback. All Float32s.
string RUDDER_FB = "actuators/rudder_fb"
string ELEVATOR_FB = "actuators/elevator_fb"
string ELEVON_PORT_FB = "actuators/elevon_port_fb"
string ELEVON_STBD_FB = "actuators/elevon_stbd_fb"
string JOINT_STATE_FB = "joint_states"

#Thrusters setpoint. All Float32s.
string THRUSTER_PORT_CMD = "actuators/thruster_port_cmd"
string THRUSTER_STBD_CMD = "actuators/thruster_stbd_cmd"
string VERTICAL_THRUSTER_BACK_PORT_CMD = "actuators/vertical_thruster_back_port_cmd"
string VERTICAL_THRUSTER_BACK_STBD_CMD = "actuators/vertical_thruster_back_stbd_cmd"
string VERTICAL_THRUSTER_FRONT_PORT_CMD = "actuators/vertical_thruster_front_port_cmd"
string VERTICAL_THRUSTER_FRONT_STBD_CMD = "actuators/vertical_thruster_front_stbd_cmd"

#Thrusters hardware setpoint. Used by the captain
string HARDWARE_THRUSTER_PORT_CMD = "hardware/thruster_port_cmd"
string HARDWARE_THRUSTER_STBD_CMD = "hardware/thruster_stbd_cmd"
string HARDWARE_VERTICAL_THRUSTER_BACK_PORT_CMD = "hardware/vertical_thruster_back_port_cmd"
string HARDWARE_VERTICAL_THRUSTER_BACK_STBD_CMD = "hardware/vertical_thruster_back_stbd_cmd"
string HARDWARE_VERTICAL_THRUSTER_FRONT_PORT_CMD = "hardware/vertical_thruster_front_port_cmd"
string HARDWARE_VERTICAL_THRUSTER_FRONT_STBD_CMD = "hardware/vertical_thruster_front_stbd_cmd"

#Thrusters feedback
string THRUSTER_PORT_FB = "actuators/thruster_port_fb"
string THRUSTER_STBD_FB = "actuators/thruster_stbd_fb"
string VERTICAL_THRUSTER_BACK_PORT_FB = "actuators/vertical_thruster_back_port_fb"
string VERTICAL_THRUSTER_BACK_STBD_FB = "actuators/vertical_thruster_back_stbd_fb"
string VERTICAL_THRUSTER_FRONT_PORT_FB = "actuators/vertical_thruster_front_port_fb"
string VERTICAL_THRUSTER_FRONT_STBD_FB = "actuators/vertical_thruster_front_stbd_fb"


#Extended interface
string EXTENDED_STATUS_TOPIC = "extended/status"
string EXTENDED_SETTINGS_TOPIC = "extended/settings_cmd"
string EXTENDED_INTERNAL_TEMPERATURE_TOPIC = "extended/internal_temperature"
string EXTENDED_INTERNAL_PRESSURE_TOPIC = "extended/internal_pressure"

string EXTENDED_RUDDER_FB_TOPIC = "extended/actuators/rudder_fb"
string EXTENDED_ELEVATOR_FB_TOPIC = "extended/actuators/elevator_fb"
string EXTENDED_PORT_ELEVON_FB_TOPIC = "extended/actuators/elevon_port_fb"
string EXTENDED_STBD_ELEVON_FB_TOPIC = "extended/actuators/elevon_stbd_fb"
string EXTENDED_PORT_THRUSTER_FB_TOPIC = "extended/actuators/thruster_port_fb"
string EXTENDED_STBD_THRUSTER_FB_TOPIC = "extended/actuators/thruster_stbd_fb"
string EXTENDED_VERTICAL_THRUSTER_FRONT_PORT_FB_TOPIC = "extended/actuators/vertical_thruster_front_port_fb"
string EXTENDED_VERTICAL_THRUSTER_FRONT_STBD_FB_TOPIC = "extended/actuators/vertical_thruster_front_stbd_fb"
string EXTENDED_VERTICAL_THRUSTER_BACK_PORT_FB_TOPIC = "extended/actuators/vertical_thruster_back_port_fb"
string EXTENDED_VERTICAL_THRUSTER_BACK_STBD_FB_TOPIC = "extended/actuators/vertical_thruster_back_stbd_fb"

#Extended Battery topics
string EXTENDED_BATTERY_1_TOPIC = "extended/battery1"
string EXTENDED_BATTERY_2_TOPIC = "extended/battery2"



#Communication
string SATELITE_RECEIVED_TOPIC = "communication/satelite_received"
string USBL_RECEIVED_TOPIC = "communication/usbl/received"
string USBL_TRANSMIT_TOPIC = "communication/usbl/transmit"
string USBL_RECEIVED_CHR_TOPIC = "communication/usbl/received/chr"
string USBL_CUSTOM_CMD_TOPIC = "communication/usbl/custom_command"


#Navigation
string INS_ODOM_TOPIC = "ins_odom"
string INS_RAW_TOPIC = "ix/ins"
string INS_IMU_TOPIC = "standard/imu"


#Sensors
string GPS_RAW_TOPIC = sensors/gps/raw
string GPS_TOPIC = sensors/gps

string SVS_RAW_TOPIC = sensors/svs/raw
string SVS_TOPIC = sensors/svs

string CTD_RAW_TOPIC = sensors/ctd/raw
string CTD_TOPIC = sensors/ctd

string DO_RAW_REQUEST_TOPIC = sensors/do/raw_request
string DO_RAW_TOPIC = sensors/do/raw
string DO_TOPIC = sensors/do

string TURB_RAW_TOPIC = sensors/turbidity/raw
string TURB_TOPIC = sensors/turbidity

string FLUORESCENCE_RAW_TOPIC = sensors/fluorescence/raw
string FLUORESCENCE_TOPIC = sensors/fluorescence

string DVL_TOPIC = sensors/dvl

string FLS_WC_TOPIC = sensors/fls/watercolumn
string FLS_IMAGE_TOPIC = sensors/fls/watercolumn/image

string MBES_WC_TOPIC = sensors/mbes/watercolumn
string MBES_IMAGE_TOPIC = sensors/mbes/watercolumn/image
string MBES_BATHY_TOPIC = sensors/mbes/bathymetry
string MBES_BATHY_POINTCLOUD_TOPIC = sensors/mbes/bathymetry/points

string USBL_CORRECTION_TOPIC = "sensors/usbl/correction"
# Measured USBL position of Lolo wrt to the topside unit in a local ENU frame.
string USBL_RELATIVE_TOPIC = "sensors/usbl/relative_pose"

string LEAK_TOPIC = "sensor/leak"
