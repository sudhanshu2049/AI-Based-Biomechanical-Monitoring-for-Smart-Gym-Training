#ifndef BIOMECHANICAL_TWIN_CONFIG_H
#define BIOMECHANICAL_TWIN_CONFIG_H

constexpr unsigned long SERIAL_BAUD_RATE = 115200;
constexpr int I2C_SDA_PIN = 21;
constexpr int I2C_SCL_PIN = 23;
constexpr uint8_t BICEP_MPU6050_ADDRESS = 0x68;   // AD0 tied LOW
constexpr uint8_t FOREARM_MPU6050_ADDRESS = 0x69; // AD0 tied HIGH
constexpr uint8_t MAX30100_CONFIGURED_ADDRESS = 0x57;
constexpr unsigned long SAMPLE_INTERVAL_MS = 10; // approximately 100 Hz per sensor
constexpr unsigned long STATUS_INTERVAL_MS = 5000;
constexpr unsigned long MAX30100_RETRY_INTERVAL_MS = 2000;
constexpr unsigned long MAX30100_REPORT_INTERVAL_MS = 1000;
constexpr unsigned long I2C_MUTEX_TIMEOUT_MS = 2;

#endif
