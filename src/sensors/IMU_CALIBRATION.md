# IMU gyroscope bias calibration

The preliminary right-arm calibration profile was calculated from stationary
gyroscope measurements stored in MySQL workout session **15** on **26 November
2026**. Values are in degrees per second (°/s).

| Sensor | I²C address | X bias | Y bias | Z bias |
| --- | --- | ---: | ---: | ---: |
| Bicep | `0x68` | `1.9381` | `-0.2273` | `-0.5623` |
| Forearm | `0x69` | `-3.5553` | `-0.7308` | `0.2924` |

The correction is axis-wise subtraction: `corrected = raw - bias`. The profile
is specific to the right arm and should not be applied to left-arm captures.
It is **gyroscope bias calibration only**, not complete orientation
calibration. Accelerometer calibration and sensor fusion are not implemented;
validated elbow-angle estimation from IMU data remains future work.

In Python, call `src.sensors.imu_calibration.correct_gyroscope_bias(position,
gyro_dps)` for a gyro-axis mapping. `calibrate_sample_packet(packet,
selected_arm="right")` returns a copy containing `gyro_corrected_dps` while
preserving the original `gyro_dps`. The live reader checks the selected arm on
the existing workout session and applies this profile only when it is
explicitly `right`; left-arm and unknown-arm sessions remain uncorrected. It
continues to save the raw gyro axes in the existing MySQL columns. No
historical values are changed.
