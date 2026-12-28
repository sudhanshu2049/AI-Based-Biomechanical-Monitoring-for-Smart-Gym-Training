-- Additive migration for raw MAX30100 estimates.
-- Existing imu_sensor_data remains unchanged because it stores only MPU axes.
CREATE TABLE IF NOT EXISTS max30100_sensor_data (
    max30100_record_id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    session_id BIGINT NOT NULL,
    sensor_id VARCHAR(16) NOT NULL DEFAULT 'MAX30100',
    recorded_at DATETIME(6) NOT NULL,
    timestamp_ms BIGINT UNSIGNED NOT NULL,
    heart_rate_bpm DECIMAL(5,1) NULL,
    spo2_percent TINYINT UNSIGNED NULL,
    valid BOOLEAN NOT NULL,
    heart_rate_valid BOOLEAN NOT NULL,
    spo2_valid BOOLEAN NOT NULL,
    signal_quality VARCHAR(64) NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (max30100_record_id),
    KEY ix_max30100_session_recorded (session_id, recorded_at),
    CONSTRAINT ck_max30100_sensor CHECK (sensor_id = 'MAX30100'),
    CONSTRAINT ck_max30100_valid CHECK (valid = (heart_rate_valid AND spo2_valid)),
    CONSTRAINT ck_max30100_hr CHECK (
        (heart_rate_valid = FALSE AND heart_rate_bpm IS NULL)
        OR (heart_rate_valid = TRUE AND heart_rate_bpm BETWEEN 30 AND 220)
    ),
    CONSTRAINT ck_max30100_spo2 CHECK (
        (spo2_valid = FALSE AND spo2_percent IS NULL)
        OR (spo2_valid = TRUE AND spo2_percent BETWEEN 70 AND 100)
    ),
    CONSTRAINT fk_max30100_session FOREIGN KEY (session_id)
        REFERENCES workout_sessions (session_id) ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
