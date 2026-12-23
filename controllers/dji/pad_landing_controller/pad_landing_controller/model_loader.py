"""Read the identified discrete velocity model."""

from pathlib import Path

import numpy as np
import yaml


def load_discrete_model(
    model_path: str | Path,
) -> tuple[float, np.ndarray, np.ndarray, np.ndarray]:
    """Return the model period, XY state/input matrices and XYZ DC gains.

    Each channel has G(z) = numerator / (denominator[0]*z + denominator[1]),
    corresponding to v[k+1] = a*v[k] + b*u[k].
    """
    with Path(model_path).open(encoding='utf-8') as stream:
        model = yaml.safe_load(stream)
    if not isinstance(model, dict) or not isinstance(model.get('channels'), dict):
        raise ValueError('Discrete model must contain fs and a channels mapping')
    sample_rate_hz = float(model.get('fs', 0.0))
    if not np.isfinite(sample_rate_hz) or sample_rate_hz <= 0.0:
        raise ValueError('Model fs must be finite and positive')
    dt = 1.0 / sample_rate_hz

    velocity_coefficients, input_coefficients, dc_gains = [], [], []
    for name in ('Gxd', 'Gyd', 'Gzd'):
        channel = model['channels'].get(name)
        if not isinstance(channel, dict):
            raise ValueError(f'Model is missing channel {name}')
        numerator = np.asarray(channel.get('num_b', []), dtype=float)
        denominator = np.asarray(channel.get('den_a', []), dtype=float)
        if (numerator.shape != (1,) or denominator.shape != (2,)
                or not np.isfinite(np.r_[numerator, denominator]).all()
                or abs(denominator[0]) < 1e-12):
            raise ValueError(
                f'{name} requires a constant numerator and first-order denominator')
        if not np.isclose(float(channel.get('dt', dt)), dt, rtol=1e-9, atol=1e-12):
            raise ValueError(f'{name} sample time does not match model fs')
        a = -denominator[1] / denominator[0]
        b = numerator[0] / denominator[0]
        if abs(a) >= 1.0 or abs(b) < 1e-12:
            raise ValueError(f'{name} must be stable and have a nonzero input gain')
        dc_gain = float(channel.get('dc_gain', b / (1.0 - a)))
        if not np.isfinite(dc_gain) or abs(dc_gain) < 1e-12:
            raise ValueError(f'{name} DC gain must be finite and nonzero')
        velocity_coefficients.append(a)
        input_coefficients.append(b)
        dc_gains.append(dc_gain)

    # State: [relative_x, relative_y, relative_vx, relative_vy].
    a_x, a_y = velocity_coefficients[:2]
    b_x, b_y = input_coefficients[:2]
    a_xy = np.array([
        [1.0, 0.0, dt, 0.0],
        [0.0, 1.0, 0.0, dt],
        [0.0, 0.0, a_x, 0.0],
        [0.0, 0.0, 0.0, a_y],
    ])
    b_xy = np.array([
        [0.0, 0.0],
        [0.0, 0.0],
        [b_x, 0.0],
        [0.0, b_y],
    ])
    return dt, a_xy, b_xy, np.asarray(dc_gains)
