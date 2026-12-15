string ABORT_TOPIC = 'smarc/abort' #empty

int8 VEHICLE_HEALTH_READY = 0
int8 VEHICLE_HEALTH_WAITING = 1
int8 VEHICLE_HEALTH_ERROR = 2
string VEHICLE_HEALTH_TOPIC = 'smarc/vehicle_health' #int
string OFFICER_HEALTH_TOPIC = 'smarc/officer_health' #int8, VEHICLE_HEALTH_READY / WAITING / ERROR

string ODOM_TOPIC = 'smarc/odom'  #odom
string HEADING_TOPIC = 'smarc/heading' #float32
string COURSE_TOPIC = 'smarc/course' #float32
string SPEED_TOPIC = 'smarc/speed' #float32
string POS_LATLON_TOPIC = 'smarc/latlon' #geopoint
string BATTERY_PERCENT_TOPIC = 'smarc/battery_percent' #float32
string DEPTH_TOPIC = 'smarc/depth' #float32
string ALTITUDE_TOPIC = 'smarc/altitude' #float32

string HUMAN_LOG_TOPIC = 'smarc/human_log' #string
string HUMAN_LOG_SIGNAL_TOPIC = 'smarc/human_log/signal' #bool

string CHECK_GEOFENCE_SERVICE_TOPIC = 'smarc/srv/check_geofence' # geographic_msgs/srv/GetGeoPath
string GEOFENCE_SERVICE_TOPIC = 'smarc/srv/geofence' # smarc_msgs/srv/BaseService, sets the geofence or turns it off
string GEOFENCE_STATUS_TOPIC = 'smarc/geofence_status' # smarc_msgs/msg/GeofenceStatusStamped
string GEOFENCE_POLYGONS_TOPIC = 'smarc/geofence_polygons' #smarc_msgs/msg/GeofencePolygonsStamped

string CANCEL_EMERGENCY_SERVICE_TOPIC = 'smarc/srv/cancel_emergency'

################
# WARA-PS Topics
################
## Level 1
string WARA_PS_HEARTBEAT_TOPIC = 'waraps/heartbeat'
string WARA_PS_SENSOR_INFO_TOPIC = 'waraps/sensor_info'
string WARA_PS_SENSOR_PREFIX = 'waraps/sensor'
string WARA_PS_SENSOR_POSITION_TOPIC = 'waraps/sensor/position'
string WARA_PS_SENSOR_HEADING_TOPIC = 'waraps/sensor/heading'
string WARA_PS_SENSOR_COURSE_TOPIC = 'waraps/sensor/course'
string WARA_PS_SENSOR_SPEED_TOPIC = 'waraps/sensor/speed'
string WARA_PS_SENSOR_DEPTH_TOPIC = 'waraps/sensor/depth'
string WARA_PS_SENSOR_ALTITUDE_TOPIC = 'waraps/sensor/altitude'
string WARA_PS_SENSOR_ROLL_TOPIC = 'waraps/sensor/roll'
string WARA_PS_SENSOR_PITCH_TOPIC = 'waraps/sensor/pitch'
string WARA_PS_SENSOR_EXECUTING_TASKS_TOPIC = 'waraps/sensor/executing_tasks'
string WARA_PS_SENSOR_HEALTH_TOPIC = 'waraps/sensor/health' # JSON string "ready", "waiting" or "error", from VEHICLE_HEALTH_TOPIC
string WARA_PS_SENSOR_EXECUTING_SERVICES_TOPIC = 'waraps/sensor/executing_services'

## Level 2
string WARA_PS_DIRECT_EXECUTION_INFO_TOPIC = 'waraps/direct_execution_info'
string WARA_PS_EXEC_RESPONSE_TOPIC = 'waraps/exec/response'
string WARA_PS_EXEC_FEEDBACK_TOPIC = 'waraps/exec/feedback'
string WARA_PS_EXEC_COMMAND_TOPIC = 'waraps/exec/command'

# Level 3
string WARA_PS_TST_EXEC_INFO_TOPIC = 'waraps/tst_execution_info'
string WARA_PS_TST_COMMAND_TOPIC = 'waraps/tst/command'
string WARA_PS_TST_RESPONSE_TOPIC = 'waraps/tst/response'
string WARA_PS_TST_FEEDBACK_TOPIC = 'waraps/tst/feedback'

# WARA-PS Abort Topic
string WARA_PS_ABORT_TOPIC = 'waraps/abort'

# Action Server Heartbeat
string WARA_PS_ACTION_SERVER_HB_TOPIC = 'waraps/action_server_heartbeat'

# Service heartbeats and feedback
string WARA_PS_SERVICE_HB_TOPIC = 'waraps/service_heartbeat'
string WARA_PS_SERVICE_RUNNING_HB_TOPIC = 'waraps/service_running_heartbeat'
string WARA_PS_SERVICE_FEEDBACK_TOPIC = 'waraps/service_feedback'

# Services over WARA-PS, a SMaRC extension: the spec has no services
string WARA_PS_SRV_EXECUTION_INFO_TOPIC = 'waraps/srv_execution_info'
string WARA_PS_SRV_COMMAND_TOPIC = 'waraps/srv/command'
string WARA_PS_SRV_RESPONSE_TOPIC = 'waraps/srv/response'
string WARA_PS_SRV_FEEDBACK_TOPIC = 'waraps/srv/feedback'

# MQTT Bridge Heartbeat, std_msgs/Empty while str_json_mqtt_bridge has the broker.
# Relative to the bridge node's namespace (/<robot_name>/waraps), so it is /<robot_name>/waraps/mqtt_bridge_heartbeat.
string WARA_PS_MQTT_BRIDGE_HEARTBEAT_TOPIC = 'mqtt_bridge_heartbeat'
