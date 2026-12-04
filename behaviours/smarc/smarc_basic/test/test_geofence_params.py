"""What the geofence service makes of a set's params, without a ROS graph."""

import pytest

from smarc_basic.geofence_params import FenceChange, parse_fence_change

SQUARE = [
    {'latitude': 59.0, 'longitude': 18.0, 'altitude': 0.0},
    {'latitude': 59.0, 'longitude': 18.1, 'altitude': 0.0},
    {'latitude': 59.1, 'longitude': 18.1, 'altitude': 0.0},
    {'latitude': 59.1, 'longitude': 18.0, 'altitude': 0.0},
]


def polygon_params(**overrides: object) -> dict:
    params: dict = {
        'waypoints': SQUARE,
        'stay-inside': True,
        'ceiling-altitude': 20.0,
        'floor-altitude': 8.0,
    }
    params.update(overrides)
    return params


def test_polygon_from_the_plugin_task() -> None:
    change = parse_fence_change(polygon_params())
    assert isinstance(change, FenceChange)
    assert [(p.latitude, p.longitude) for p in change.polygon] == [(59.0, 18.0), (59.0, 18.1), (59.1, 18.1), (59.1, 18.0)]
    assert change.stay_inside
    assert (change.ceiling_altitude, change.floor_altitude) == (20.0, 8.0)
    assert not change.reset_fences
    assert not change.reset_islands


def test_stay_inside_defaults_to_true() -> None:
    params = polygon_params()
    del params['stay-inside']
    assert parse_fence_change(params).stay_inside


def test_island() -> None:
    assert not parse_fence_change(polygon_params(**{'stay-inside': False})).stay_inside


def test_ceiling_not_above_floor_means_no_altitude_limits() -> None:
    # The plugin's defaults (ceiling -1, floor 1) mean "no altitude limits".
    change = parse_fence_change(polygon_params(**{'ceiling-altitude': -1.0, 'floor-altitude': 1.0}))
    assert change.ceiling_altitude is None
    assert change.floor_altitude is None


def test_off() -> None:
    change = parse_fence_change({'reset-geofence': True, 'reset-islands': True})
    assert change.polygon is None
    assert change.reset_fences
    assert change.reset_islands


def test_replace_in_one_set() -> None:
    change = parse_fence_change(polygon_params(**{'reset-geofence': True}))
    assert change.reset_fences
    assert not change.reset_islands
    assert len(change.polygon) == 4


@pytest.mark.parametrize('params, reason', [
    ({}, 'waypoints'),
    ({'stay-inside': True}, 'waypoints'),
    (polygon_params(waypoints=SQUARE[:2]), 'at least 3'),
    (polygon_params(waypoints='59,18'), 'list'),
    (polygon_params(waypoints=[{'latitude': 59.0}] * 3), 'longitude'),
    (polygon_params(waypoints=[{'latitude': 'north', 'longitude': 18.0}] * 3), 'latitude'),
    (polygon_params(**{'stay-inside': 'false'}), 'stay-inside'),
    ({'waypoints': SQUARE, 'floor-altitude': 0.0}, 'ceiling-altitude'),
    ({'waypoints': SQUARE, 'ceiling-altitude': 10.0}, 'floor-altitude'),
    ({'reset-geofence': 'yes'}, 'reset-geofence'),
    ({'reset-geofence': False}, 'waypoints'),
    ({'reset-islands': False}, 'waypoints'),
])
def test_bad_params_say_what_is_wrong(params: dict, reason: str) -> None:
    with pytest.raises(ValueError, match=reason):
        parse_fence_change(params)
