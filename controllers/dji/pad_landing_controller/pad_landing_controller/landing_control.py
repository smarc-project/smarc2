"""XY LQR and vertical PD calculations for landing on pad."""

from collections.abc import Sequence
from pathlib import Path

import numpy as np
from scipy.linalg import solve_discrete_are

from .model_loader import load_discrete_model


class LandingControl:
    """Compute velocity commands.

    Relative state: drone - pad. 
    All vectors must already use the same controller axes, with Z pointing up 
    and height measured at the landing gear.
    """

    COMMAND_CUTOFF_HZ = 1.5
    MAX_COMMAND_RATE_MPS2 = (2.0, 2.0, 0.5)

    def __init__(
        self,
        model_path: str | Path,
        q_diagonal_xy: Sequence[float] = (2.0, 2.0, 8.0, 8.0),
        r_diagonal_xy: Sequence[float] = (4.0, 4.0),
        *,
        z_kp: float = 0.55,
        z_kd: float = 0.30,
        max_up_speed_mps: float = 0.45,
        command_cutoff_hz: float = COMMAND_CUTOFF_HZ,
        max_command_rate_mps2: Sequence[float] = MAX_COMMAND_RATE_MPS2,
    ) -> None:
        """Initialize the vehicle model, horizontal LQR and command settings."""
        self.dt, a_xy, b_xy, self.dc_gain = load_discrete_model(model_path)

        q_values = np.asarray(q_diagonal_xy, dtype=float)
        r_values = np.asarray(r_diagonal_xy, dtype=float)
        if (q_values.shape != (4,) or not np.isfinite(q_values).all()
                or np.any(q_values < 0.0)):
            raise ValueError('q_diagonal_xy must contain four finite nonnegative values')
        if (r_values.shape != (2,) or not np.isfinite(r_values).all()
                or np.any(r_values <= 0.0)):
            raise ValueError('r_diagonal_xy must contain two finite positive values')

        # Q weights relative position/velocity errors, R weights command effort.
        state_weights = np.diag(q_values)
        command_weights = np.diag(r_values)
        riccati_solution = solve_discrete_are(a_xy, b_xy, state_weights, command_weights)
        self.gain = np.linalg.solve(command_weights + b_xy.T @ riccati_solution @ b_xy, b_xy.T @ riccati_solution @ a_xy)

        self._z_kp = float(z_kp)
        self._z_kd = float(z_kd)
        self._max_up_speed_mps = float(max_up_speed_mps)
        self._command_cutoff_hz = float(command_cutoff_hz)
        self._max_command_rate_mps2 = np.asarray(max_command_rate_mps2, dtype=float)
        tuning = np.array([self._z_kp, self._z_kd, self._max_up_speed_mps])
        if not np.isfinite(tuning).all() or np.any(tuning < 0.0):
            raise ValueError('PD gains and upward speed limit must be finite and nonnegative')
        if not np.isfinite(self._command_cutoff_hz):
            raise ValueError('Command cutoff must be finite; zero disables the low-pass filter')
        if (self._max_command_rate_mps2.shape != (3,)
                or not np.isfinite(self._max_command_rate_mps2).all()
                or np.any(self._max_command_rate_mps2 < 0.0)):
            raise ValueError('Command rate limits must contain three finite nonnegative values')
        self._last_command = np.zeros(3)

    def reset(self) -> None:
        """Clear command history before starting another control attempt."""
        self._last_command[:] = 0.0

    def compute(
        self,
        relative_position: np.ndarray,
        relative_velocity: np.ndarray,
        pad_velocity: np.ndarray,
        height_reference: float,
        vertical_reference_velocity: float,
        dt: float,
        *,
        max_xy_speed_mps: float,
        max_down_speed_mps: float,
    ) -> np.ndarray:
        """Calculate a filtered velocity command using dt and the current speed limits.

        The LQR gain uses the model's fixed sample time.
        """
        for vector in (relative_position, relative_velocity, pad_velocity):
            if vector.shape != (3,) or not np.isfinite(vector).all():
                raise ValueError(
                    'Position and velocities must be finite three-dimensional vectors')
        if not np.isfinite([height_reference, vertical_reference_velocity]).all():
            raise ValueError('Height and vertical velocity references must be finite')
        if not np.isfinite(dt) or dt < 0.0:
            raise ValueError('Elapsed time must be finite and nonnegative')
        if (not np.isfinite([max_xy_speed_mps, max_down_speed_mps]).all()
                or min(max_xy_speed_mps, max_down_speed_mps) < 0.0):
            raise ValueError('Phase speed limits must be finite and nonnegative')

        # Match the pad's motion, then correct the remaining tracking errors.
        feedforward = pad_velocity / self.dc_gain
        feedforward[2] += vertical_reference_velocity / self.dc_gain[2]

        lqr_state = np.array([
            relative_position[0], 
            relative_position[1],
            relative_velocity[0], 
            relative_velocity[1],
        ])
        feedback_xy = -self.gain @ lqr_state

        height_error = relative_position[2] - height_reference
        vertical_speed_error = relative_velocity[2] - vertical_reference_velocity
        feedback_z = -self._z_kp * height_error - self._z_kd * vertical_speed_error
        feedback = np.array([feedback_xy[0], feedback_xy[1], feedback_z])
        raw_command = feedforward + feedback

        lower_limits = np.array([-max_xy_speed_mps, -max_xy_speed_mps, -max_down_speed_mps])
        upper_limits = np.array([max_xy_speed_mps, max_xy_speed_mps, self._max_up_speed_mps])
        limited_command = np.clip(raw_command, lower_limits, upper_limits)

        filtered_command = limited_command
        if self._command_cutoff_hz > 0.0:
            filter_weight = 1.0 - np.exp(-2.0 * np.pi * self._command_cutoff_hz * dt)
            filtered_command = (self._last_command
                                + filter_weight * (limited_command - self._last_command))

        # Limit the change from the previous command, then enforce speed limits again.
        command_change = filtered_command - self._last_command
        max_change = self._max_command_rate_mps2 * dt
        limited_change = np.clip(command_change, -max_change, max_change)
        command = np.clip(self._last_command + limited_change, lower_limits, upper_limits)
        self._last_command = command.copy()
        return command
