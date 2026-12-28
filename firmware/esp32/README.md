# ESP32 dual-MPU6050 serial stream

The sketch uses the ESP32 DevKit V1 default I2C pins: SDA GPIO 21 and SCL GPIO
22. Both MPU6050 boards share SDA, SCL, 3.3 V, and ground. Keep the sensor
grounds and ESP32 ground common.

## I2C address selection

The MPU6050 AD0 pin selects the low address bit:

| Sensor  | AD0 wiring       | I2C address | Database `sensor_position` |
| ------- | ---------------- | ----------- | ---------------------------- |
| Bicep   | Tie AD0 to GND   | `0x68`    | `bicep`                    |
| Forearm | Tie AD0 to 3.3 V | `0x69`    | `forearm`                  |

Do not leave either AD0 pin floating. The sketch checks that each address ACKs
and that its WHO_AM_I register reports `0x68`; it also checks sensor setup
writes. It periodically emits one `sensor_status` JSON line per address. The
Python reader saves no samples until it has received positive status lines for
both sensors. A missing or miswired sensor is reported as `detected:false` and
must be corrected before a two-sensor capture.

## Newline-delimited JSON protocol

Serial baud rate is 115200. Every JSON object is terminated with LF (`\n`).
Status messages use this shape:

```json
{"type":"sensor_status","sensor_position":"bicep","i2c_address":"0x68","detected":true,"elapsed_ms":1234}
```

The sketch emits one sample line per sensor per sampling pass. Each sample has
the same elapsed ESP32 `millis()` time for that pass. Acceleration uses g at
the configured +/-2 g range; gyroscope values use degrees/second at +/-250
dps. The MPU6050 raw scales are 16384 LSB/g and 131 LSB/(degree/second).

```json
{"type":"sample","sensor_position":"bicep","i2c_address":"0x68","elapsed_ms":1240,"accel_g":{"x":0.01,"y":-0.02,"z":1.00},"gyro_dps":{"x":1.2,"y":-0.4,"z":0.0}}
{"type":"sample","sensor_position":"forearm","i2c_address":"0x69","elapsed_ms":1240,"accel_g":{"x":0.00,"y":0.01,"z":0.99},"gyro_dps":{"x":0.7,"y":0.1,"z":-0.2}}
```

Each sample maps to one existing `imu_sensor_data` row: `session_id`,
`sensor_position`, `recorded_at`, `accelerometer_x/y/z`, and `gyroscope_x/y/z`.
The current table has no `elapsed_ms` column. The reader uses elapsed time to
derive `recorded_at` from the host receipt time of the first sample; the raw
elapsed value is not separately stored.

## Run after wiring

Start a camera capture in the project environment, select an arm, and press
`S`. The camera prints the created workout session ID. In a second terminal,
run the IMU reader with that ID (COM11 and 115200 baud are the configured
defaults):

```powershell
.\.venv\Scripts\python.exe -m src.sensors.imu_reader --session-id 12345
```

Replace `12345` with the numeric session ID printed by the camera process.

Stop the IMU reader with Ctrl+C before ending the camera capture with `Q`.
The reader prints committed sample counts for each sensor. To confirm rows in
the database, query that session:

```sql
SELECT sensor_position, COUNT(*) AS sample_count,
       MIN(recorded_at) AS first_sample, MAX(recorded_at) AS last_sample
FROM imu_sensor_data
WHERE session_id = <SESSION_ID>
GROUP BY sensor_position;
```
