# Debug of the landing FSM and its latest relative state estimate
std_msgs/Header header

string state_name
string detail
bool estimate_valid
bool prediction_active

# Landing-gear position and velocity relative to the pad, in the map frame
geometry_msgs/Vector3 relative_position
geometry_msgs/Vector3 relative_velocity
float64 height_reference # desired clearance
bool descent_allowed