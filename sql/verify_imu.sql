SELECT
    sensor_position,
    COUNT(*) AS sample_count,
    MIN(recorded_at) AS first_sample,
    MAX(recorded_at) AS last_sample
FROM imu_sensor_data
WHERE
    session_id = 5
GROUP BY
    sensor_position;


    DESCRIBE imu_sensor_data;


    SELECT
    sensor_position,
    COUNT(*) AS total_samples,
    ROUND(AVG(accelerometer_x), 4) AS accel_x_avg,
    ROUND(AVG(accelerometer_y), 4) AS accel_y_avg,
    ROUND(AVG(accelerometer_z), 4) AS accel_z_avg,
    ROUND(AVG(gyroscope_x), 4) AS gyro_x_bias,
    ROUND(AVG(gyroscope_y), 4) AS gyro_y_bias,
    ROUND(AVG(gyroscope_z), 4) AS gyro_z_bias,
    ROUND(STDDEV_POP(gyroscope_x), 4) AS gyro_x_noise,
    ROUND(STDDEV_POP(gyroscope_y), 4) AS gyro_y_noise,
    ROUND(STDDEV_POP(gyroscope_z), 4) AS gyro_z_noise
FROM imu_sensor_data
WHERE
    session_id = 14
GROUP BY
    sensor_position;


    SELECT
    sensor_position,
    ROUND(
        STDDEV_POP(accelerometer_x),
        4
    ) AS accel_x_noise,
    ROUND(
        STDDEV_POP(accelerometer_y),
        4
    ) AS accel_y_noise,
    ROUND(
        STDDEV_POP(accelerometer_z),
        4
    ) AS accel_z_noise,
    ROUND(STDDEV_POP(gyroscope_x), 4) AS gyro_x_noise,
    ROUND(STDDEV_POP(gyroscope_y), 4) AS gyro_y_noise,
    ROUND(STDDEV_POP(gyroscope_z), 4) AS gyro_z_noise
FROM imu_sensor_data
WHERE
    session_id = 14
GROUP BY
    sensor_position;

    SELECT
    session_id,
    sensor_position,
    COUNT(*) AS sample_count,
    MIN(recorded_at) AS first_sample,
    MAX(recorded_at) AS last_sample
FROM imu_sensor_data
GROUP BY
    session_id,
    sensor_position
ORDER BY last_sample DESC
LIMIT 4;

SELECT
    session_id,
    sensor_position,
    COUNT(*) AS samples,
    ROUND(AVG(gyroscope_x), 4) AS gyro_x_bias,
    ROUND(AVG(gyroscope_y), 4) AS gyro_y_bias,
    ROUND(AVG(gyroscope_z), 4) AS gyro_z_bias,
    ROUND(STDDEV_POP(gyroscope_x), 4) AS gyro_x_noise,
    ROUND(STDDEV_POP(gyroscope_y), 4) AS gyro_y_noise,
    ROUND(STDDEV_POP(gyroscope_z), 4) AS gyro_z_noise,
    ROUND(
        STDDEV_POP(accelerometer_x),
        4
    ) AS accel_x_noise,
    ROUND(
        STDDEV_POP(accelerometer_y),
        4
    ) AS accel_y_noise,
    ROUND(
        STDDEV_POP(accelerometer_z),
        4
    ) AS accel_z_noise
FROM imu_sensor_data
WHERE
    session_id IN (14, 15)
GROUP BY
    session_id,
    sensor_position
ORDER BY session_id, sensor_position;