-- Additive Stage 7 migration.
-- Review first; run once against biomechanical_digital_twin when approved.
-- This creates a separate IMU repetition table so existing camera repetition
-- counts and technique-analysis relationships remain unchanged.
CREATE TABLE imu_repetition_records (
    imu_rep_id BIGINT NOT NULL AUTO_INCREMENT,
    athlete_id BIGINT NOT NULL,
    session_id BIGINT NOT NULL,
    arm VARCHAR(8) NOT NULL,
    rep_number INT UNSIGNED NOT NULL,
    elapsed_start_ms BIGINT UNSIGNED NULL,
    elapsed_peak_ms BIGINT UNSIGNED NULL,
    elapsed_end_ms BIGINT UNSIGNED NULL,
    recorded_at DATETIME(6) NULL,
    minimum_angle_degrees DOUBLE NOT NULL,
    maximum_angle_degrees DOUBLE NOT NULL,
    peak_angle_degrees DOUBLE NOT NULL,
    rom_degrees DOUBLE NOT NULL,
    concentric_duration_seconds DOUBLE NOT NULL,
    eccentric_duration_seconds DOUBLE NOT NULL,
    total_duration_seconds DOUBLE NOT NULL,
    concentric_speed_degrees_per_second DOUBLE NULL,
    eccentric_speed_degrees_per_second DOUBLE NULL,
    mean_speed_degrees_per_second DOUBLE NULL,
    source_modality VARCHAR(8) NOT NULL DEFAULT 'imu',
    is_valid BOOLEAN NOT NULL,
    measurement_status VARCHAR(64) NOT NULL,
    calibration_profile VARCHAR(128) NOT NULL,
    sensor_alignment_config JSON NOT NULL,
    hinge_axis_config JSON NOT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (imu_rep_id),
    UNIQUE KEY uq_imu_rep_session_number (session_id, rep_number),
    KEY ix_imu_rep_athlete_session (athlete_id, session_id),
    KEY ix_imu_rep_session_time (session_id, recorded_at),
    CONSTRAINT ck_imu_rep_arm CHECK (arm IN ('left', 'right')),
    CONSTRAINT ck_imu_rep_source CHECK (source_modality = 'imu'),
    CONSTRAINT fk_imu_rep_athlete FOREIGN KEY (athlete_id)
        REFERENCES athletes (athlete_id) ON DELETE RESTRICT,
    CONSTRAINT fk_imu_rep_session FOREIGN KEY (session_id)
        REFERENCES workout_sessions (session_id) ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
