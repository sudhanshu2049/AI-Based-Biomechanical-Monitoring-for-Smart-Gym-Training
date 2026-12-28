USE biomechanical_digital_twin;

SELECT
    TABLE_NAME,
    COLUMN_NAME,
    COLUMN_TYPE,
    IS_NULLABLE,
    COLUMN_KEY,
    COLUMN_DEFAULT,
    EXTRA
FROM INFORMATION_SCHEMA.COLUMNS
WHERE
    TABLE_SCHEMA = 'biomechanical_digital_twin'
    AND TABLE_NAME IN (
        'workout_sessions',
        'repetition_records',
        'biomechanical_measurements',
        'imu_sensor_data',
        'technique_analysis'
    )
ORDER BY TABLE_NAME, ORDINAL_POSITION;