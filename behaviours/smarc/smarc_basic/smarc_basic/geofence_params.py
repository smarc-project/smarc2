"""What a set of the geofence service asks for, read from its params JSON.

The params, all optional on their own, but a set needs waypoints or a reset:
    waypoints         at least 3 {latitude, longitude} points: a polygon to add
    stay-inside       true (default): a fence to stay inside; false: an island to stay out of
    ceiling-altitude  required with waypoints; ceiling <= floor means no altitude limits
    floor-altitude    required with waypoints
    reset-geofence    true: drop the fences and the altitude limits first
    reset-islands     true: drop the islands first
Off is {"reset-geofence": true, "reset-islands": true}.

Kept apart from the node so it can be checked without a ROS graph.
"""

from dataclasses import dataclass

from geographic_msgs.msg import GeoPoint


@dataclass(frozen=True)
class FenceChange:
    """One set of the geofence service. The resets happen first, then the polygon is added,
    so one set can replace the fence."""
    reset_fences: bool
    reset_islands: bool
    polygon: list[GeoPoint] | None  # None: nothing to add
    stay_inside: bool  # the polygon is a fence to stay inside, or an island to stay out of
    ceiling_altitude: float | None  # None: no altitude limits
    floor_altitude: float | None


def parse_fence_change(params: dict) -> FenceChange:
    """Read the params of a geofence set. Raises ValueError saying what is wrong, so the
    caller gets that as the refusal instead of a fence that is half set."""
    reset_fences = _flag(params, 'reset-geofence', False)
    reset_islands = _flag(params, 'reset-islands', False)
    if 'waypoints' not in params:
        # Without this check an empty set would be accepted and do nothing, which reads as
        # "fence is up" to whoever sent it.
        if 'reset-geofence' not in params and 'reset-islands' not in params:
            raise ValueError('params need waypoints to add a polygon, or reset-geofence / reset-islands to clear')
        return FenceChange(reset_fences=reset_fences,
                           reset_islands=reset_islands,
                           polygon=None,
                           stay_inside=True,
                           ceiling_altitude=None,
                           floor_altitude=None)

    waypoints = params['waypoints']
    if not isinstance(waypoints, list):
        raise ValueError(f'waypoints must be a list of points, got {type(waypoints).__name__}')
    if len(waypoints) < 3:
        raise ValueError(f'waypoints needs at least 3 points to make a polygon, got {len(waypoints)}')
    polygon = [_geopoint(waypoint, i) for i, waypoint in enumerate(waypoints)]

    ceiling = _number(params, 'ceiling-altitude')
    floor = _number(params, 'floor-altitude')
    # The plugin sends ceiling -1 and floor 1 by default, which the node has always read as
    # "no altitude limits" rather than a fence nothing can be inside.
    if ceiling <= floor:
        ceiling, floor = None, None

    return FenceChange(reset_fences=reset_fences,
                       reset_islands=reset_islands,
                       polygon=polygon,
                       stay_inside=_flag(params, 'stay-inside', True),
                       ceiling_altitude=ceiling,
                       floor_altitude=floor)


def _flag(params: dict, key: str, default: bool) -> bool:
    value = params.get(key, default)
    # bool('false') is True, so a string here would silently flip the meaning.
    if not isinstance(value, bool):
        raise ValueError(f'{key} must be true or false, got {value!r}')
    return value


def _number(params: dict, key: str) -> float:
    if key not in params:
        raise ValueError(f'{key} is missing')
    value = params[key]
    # bool is an int in Python; true as an altitude is a mistake, not 1 m.
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f'{key} must be a number, got {value!r}')
    return float(value)


def _geopoint(waypoint: object, index: int) -> GeoPoint:
    if not isinstance(waypoint, dict):
        raise ValueError(f'waypoint {index} must be an object with latitude and longitude, got {waypoint!r}')
    try:
        latitude = _number(waypoint, 'latitude')
        longitude = _number(waypoint, 'longitude')
    except ValueError as e:
        raise ValueError(f'waypoint {index}: {e}') from e
    # Only latitude and longitude: the polygon is flat, the ceiling and floor give its height.
    return GeoPoint(latitude=latitude, longitude=longitude)
