#ifndef SMARC_GEOREF_CPP__GEOFENCE_PATH_CHECKER_HPP_
#define SMARC_GEOREF_CPP__GEOFENCE_PATH_CHECKER_HPP_

#include <string>

#include "nav_msgs/msg/path.hpp"
#include "smarc_msgs/msg/geofence_polygons_stamped.hpp"

// Checks a path against geofence polygons. Both messages must already be in the same
// Cartesian frame. This does not transform frames or own geofence lifecycle;
// smarc_basic/geofence_node remains the source of geofence status and map-frame polygons.
namespace smarc_georef
{

struct GeofencePathCheckResult
{
  bool safe = false;
  std::string feedback;
};

// Whether the path stays inside the geofence polygons and outside the island polygons.
// The feedback is a short machine readable reason, e.g. GEOFENCE_PATH_SAFE.
GeofencePathCheckResult check_path_against_geofence(
  const nav_msgs::msg::Path & path,
  const smarc_msgs::msg::GeofencePolygonsStamped & geofence_polygons);

}  // namespace smarc_georef

#endif  // SMARC_GEOREF_CPP__GEOFENCE_PATH_CHECKER_HPP_
