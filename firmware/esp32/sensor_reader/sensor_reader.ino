#include <Arduino.h>
#include <Wire.h>
#include <BluetoothSerial.h>
#include <MAX30100_PulseOximeter.h>
#include <math.h>
#include <stdarg.h>
#include <stdio.h>
#include <string.h>
#include <freertos/FreeRTOS.h>
#include <freertos/queue.h>
#include <freertos/semphr.h>
#include <freertos/task.h>

#include "config.h"

// Newline-delimited JSON protocol (one sample line per sensor):
// {"type":"sample","sensor_position":"bicep","i2c_address":"0x68",
//  "elapsed_ms":1234,"acquired_at_us":1234567,"sequence":42,
//  "accel_g":{"x":0.01,"y":-0.02,"z":1.0},
//  "gyro_dps":{"x":1.2,"y":-0.4,"z":0.0}}
// The forearm sample uses position "forearm" and address "0x69". Acceleration
// is g at +/-2 g; gyro is degrees/second at +/-250 dps. Status lines use type
// "acquired_at_us" is ESP32 micros() sampled immediately after that sensor's
// I2C register read completes. It measures sequential read-completion skew,
// not the MPU's internal register-latch instant. "sensor_status" lines report
// detected only after ACK, WHO_AM_I, and setup.

namespace {
constexpr char BLUETOOTH_DEVICE_NAME[] = "Biomechanical_Twin";
constexpr size_t JSON_LINE_CAPACITY = 256;
constexpr UBaseType_t OUTPUT_QUEUE_LENGTH = 64;
constexpr TickType_t USB_TASK_RECEIVE_WAIT = pdMS_TO_TICKS(20);
constexpr unsigned long SENSOR_INIT_RETRY_INTERVAL_MS = 2000;
constexpr unsigned long MAX30100_POLL_INTERVAL_MS = 1;
constexpr unsigned long MAX30100_HEALTH_CHECK_INTERVAL_MS = 2000;
constexpr unsigned long MAX30100_VALID_BEAT_AGE_MS = 3000;
static_assert(MAX30100_CONFIGURED_ADDRESS == MAX30100_I2C_ADDRESS, "config.h and MAX30100lib addresses must match");
constexpr uint8_t MPU_WHO_AM_I = 0x75;
constexpr uint8_t MPU6050_PWR_MGMT_1 = 0x6B;
constexpr uint8_t MPU6050_SMPLRT_DIV = 0x19;
constexpr uint8_t MPU6050_CONFIG = 0x1A;
constexpr uint8_t MPU6050_GYRO_CONFIG = 0x1B;
constexpr uint8_t MPU6050_ACCEL_CONFIG = 0x1C;
constexpr uint8_t MPU6050_ACCEL_XOUT_H = 0x3B;
constexpr uint8_t MPU6050_ID = 0x68;
constexpr uint8_t MPU6500_ID = 0x70;
constexpr float ACCEL_LSB_PER_G = 16384.0f;  // +/-2 g range
constexpr float GYRO_LSB_PER_DPS = 131.0f;   // +/-250 degrees/second range

struct OutputLine {
  size_t length;
  char bytes[JSON_LINE_CAPACITY];
};

BluetoothSerial SerialBT;
QueueHandle_t usbTxQueue = nullptr;
QueueHandle_t bluetoothTxQueue = nullptr;
SemaphoreHandle_t i2cMutex = nullptr;
PulseOximeter max30100;
volatile bool bluetoothClientConnected = false;
volatile uint32_t usbQueueDrops = 0;
volatile uint32_t bluetoothQueueDrops = 0;
volatile uint32_t bluetoothWriteFailures = 0;
volatile uint32_t sensorReadFailures = 0;
volatile uint32_t samplePasses = 0;
portMUX_TYPE diagnosticsMux = portMUX_INITIALIZER_UNLOCKED;

bool bluetoothStarted = false;
bool bicepReady = false;
bool forearmReady = false;
unsigned long startedAt = 0;
unsigned long lastSampleAt = 0;
unsigned long lastStatusAt = 0;
unsigned long lastSensorInitAttemptAt = 0;
uint32_t bicepSampleSequence = 0;
uint32_t forearmSampleSequence = 0;
bool max30100Ready = false;
unsigned long lastMax30100InitAttemptAt = 0;
unsigned long lastMax30100HealthCheckAt = 0;
volatile unsigned long max30100LastBeatAt = 0;
bool max30100HeartRateValid = false;
bool max30100Spo2Valid = false;

bool takeI2cMutex(TickType_t timeoutTicks) {
  return i2cMutex == nullptr || xSemaphoreTake(i2cMutex, timeoutTicks) == pdTRUE;
}

void giveI2cMutex() {
  if (i2cMutex != nullptr) {
    xSemaphoreGive(i2cMutex);
  }
}

void incrementCounter(volatile uint32_t &counter) {
  portENTER_CRITICAL(&diagnosticsMux);
  ++counter;
  portEXIT_CRITICAL(&diagnosticsMux);
}

void readDiagnosticCounters(
    uint32_t &passes, uint32_t &usbDrops, uint32_t &btDrops,
    uint32_t &btFailures, uint32_t &readFailures) {
  portENTER_CRITICAL(&diagnosticsMux);
  passes = samplePasses;
  usbDrops = usbQueueDrops;
  btDrops = bluetoothQueueDrops;
  btFailures = bluetoothWriteFailures;
  readFailures = sensorReadFailures;
  portEXIT_CRITICAL(&diagnosticsMux);
}

void enqueueLatest(QueueHandle_t queue, const OutputLine &line, volatile uint32_t &dropCounter) {
  if (xQueueSend(queue, &line, 0) == pdTRUE) {
    return;
  }

  // Keep the newest values in a bounded queue. This preserves acquisition
  // timing and avoids delivering an ever-older backlog after transport stalls.
  OutputLine staleLine;
  if (xQueueReceive(queue, &staleLine, 0) == pdTRUE) {
    incrementCounter(dropCounter);
    if (xQueueSend(queue, &line, 0) == pdTRUE) {
      return;
    }
  }
  incrementCounter(dropCounter);
}

void enqueueUsbDiagnostic(const char *format, ...) {
  if (usbTxQueue == nullptr || format == nullptr) {
    return;
  }

  OutputLine line{};
  va_list args;
  va_start(args, format);
  const int length = vsnprintf(line.bytes, sizeof(line.bytes) - 1, format, args);
  va_end(args);
  if (length <= 0 || static_cast<size_t>(length) >= sizeof(line.bytes) - 1) {
    incrementCounter(usbQueueDrops);
    return;
  }

  line.bytes[length] = '\n';
  line.length = static_cast<size_t>(length) + 1;
  enqueueLatest(usbTxQueue, line, usbQueueDrops);
}

bool writeRegister(uint8_t address, uint8_t reg, uint8_t value) {
  if (!takeI2cMutex(pdMS_TO_TICKS(I2C_MUTEX_TIMEOUT_MS))) {
    return false;
  }
  Wire.beginTransmission(address);
  Wire.write(reg);
  Wire.write(value);
  const bool success = Wire.endTransmission() == 0;
  giveI2cMutex();
  return success;
}

bool writeRegisterWithDiagnostic(
    uint8_t address, const char *registerName, uint8_t reg, uint8_t value) {
  const bool success = writeRegister(address, reg, value);
  enqueueUsbDiagnostic(
      "  %-12s (0x%02X) write 0x%02X: %s",
      registerName, reg, value, success ? "ACK" : "FAILED");
  return success;
}

bool readRegisters(uint8_t address, uint8_t reg, uint8_t *data, size_t length) {
  if (!takeI2cMutex(pdMS_TO_TICKS(I2C_MUTEX_TIMEOUT_MS))) {
    return false;
  }
  Wire.beginTransmission(address);
  Wire.write(reg);
  if (Wire.endTransmission(false) != 0) {
    giveI2cMutex();
    return false;
  }

  const size_t received = Wire.requestFrom(address, static_cast<uint8_t>(length));
  if (received != length) {
    while (Wire.available()) {
      Wire.read();
    }
    giveI2cMutex();
    return false;
  }

  for (size_t index = 0; index < length; ++index) {
    data[index] = static_cast<uint8_t>(Wire.read());
  }
  giveI2cMutex();
  return true;
}

bool isSupportedMpuIdentity(uint8_t identity) {
  return identity == MPU6050_ID || identity == MPU6500_ID;
}

const char *mpuChipName(uint8_t identity) {
  if (identity == MPU6050_ID) {
    return "MPU-6050";
  }
  if (identity == MPU6500_ID) {
    return "MPU-6500";
  }
  return "unsupported device";
}

bool respondsAsSupportedMpu(uint8_t address) {
  uint8_t identity = 0;
  return readRegisters(address, MPU_WHO_AM_I, &identity, 1) &&
         isSupportedMpuIdentity(identity);
}

bool initializeSensor(const char *position, uint8_t address) {
  enqueueUsbDiagnostic("I2C initialization: %s at 0x%02X", position, address);

  if (!takeI2cMutex(pdMS_TO_TICKS(I2C_MUTEX_TIMEOUT_MS))) {
    enqueueUsbDiagnostic("  I2C address ACK: unavailable (I2C bus busy)");
    enqueueUsbDiagnostic("  Initialization result: FAILED (I2C bus busy)");
    return false;
  }
  Wire.beginTransmission(address);
  const uint8_t ackResult = Wire.endTransmission();
  giveI2cMutex();
  const bool acknowledged = ackResult == 0;
  enqueueUsbDiagnostic(
      "  I2C address ACK: %s (Wire status=%u)",
      acknowledged ? "YES" : "NO", ackResult);

  uint8_t identity = 0;
  const bool identityRead = acknowledged &&
      readRegisters(address, MPU_WHO_AM_I, &identity, 1);
  if (identityRead) {
    enqueueUsbDiagnostic("  WHO_AM_I (0x%02X): 0x%02X (%s)",
                          MPU_WHO_AM_I, identity, mpuChipName(identity));
  } else {
    enqueueUsbDiagnostic("  WHO_AM_I (0x%02X): read failed", MPU_WHO_AM_I);
  }

  if (!identityRead || !isSupportedMpuIdentity(identity)) {
    enqueueUsbDiagnostic("  PWR_MGMT_1 (0x6B) write: SKIPPED (identity not confirmed)");
    enqueueUsbDiagnostic("  GYRO_CONFIG (0x1B) write: SKIPPED (identity not confirmed)");
    enqueueUsbDiagnostic("  ACCEL_CONFIG (0x1C) write: SKIPPED (identity not confirmed)");
    enqueueUsbDiagnostic("  CONFIG (0x1A) write: SKIPPED (identity not confirmed)");
    enqueueUsbDiagnostic("  SMPLRT_DIV (0x19) write: SKIPPED (identity not confirmed)");
    enqueueUsbDiagnostic("  Initialization result: FAILED (WHO_AM_I check)");
    return false;
  }

  // These register addresses and settings are shared by MPU-6050 and MPU-6500:
  // wake with the internal clock, +/-250 dps, +/-2 g, DLPF setting 3, and a
  // 100 Hz output rate (1 kHz gyro rate divided by 1 + SMPLRT_DIV). Do not
  // short-circuit: report each transaction even if an earlier write fails.
  bool writesSucceeded = true;
  writesSucceeded &= writeRegisterWithDiagnostic(
      address, "PWR_MGMT_1", MPU6050_PWR_MGMT_1, 0x00);
  writesSucceeded &= writeRegisterWithDiagnostic(
      address, "GYRO_CONFIG", MPU6050_GYRO_CONFIG, 0x00);
  writesSucceeded &= writeRegisterWithDiagnostic(
      address, "ACCEL_CONFIG", MPU6050_ACCEL_CONFIG, 0x00);
  writesSucceeded &= writeRegisterWithDiagnostic(
      address, "CONFIG", MPU6050_CONFIG, 0x03);
  writesSucceeded &= writeRegisterWithDiagnostic(
      address, "SMPLRT_DIV", MPU6050_SMPLRT_DIV, 0x09);

  enqueueUsbDiagnostic("  Initialization result: %s (%s)",
                        writesSucceeded ? "READY" : "FAILED (configuration write)",
                        mpuChipName(identity));
  return writesSucceeded;
}

void retryFailedSensorInitialization(unsigned long now) {
  if (now - lastSensorInitAttemptAt < SENSOR_INIT_RETRY_INTERVAL_MS) {
    return;
  }

  lastSensorInitAttemptAt = now;
  if (!bicepReady) {
    bicepReady = initializeSensor("bicep", BICEP_MPU6050_ADDRESS);
  }
  if (!forearmReady) {
    forearmReady = initializeSensor("forearm", FOREARM_MPU6050_ADDRESS);
  }
}

int16_t signedWord(const uint8_t *data, size_t offset) {
  return static_cast<int16_t>((static_cast<uint16_t>(data[offset]) << 8) | data[offset + 1]);
}

void enqueueJsonLine(const char *json) {
  if (usbTxQueue == nullptr || bluetoothTxQueue == nullptr || json == nullptr) {
    return;
  }

  const size_t jsonLength = strlen(json);
  if (jsonLength + 1 > JSON_LINE_CAPACITY) {
    incrementCounter(usbQueueDrops);
    if (bluetoothClientConnected) {
      incrementCounter(bluetoothQueueDrops);
    }
    return;
  }

  OutputLine line{};
  memcpy(line.bytes, json, jsonLength);
  line.bytes[jsonLength] = '\n';
  line.length = jsonLength + 1;

  // Acquisition never waits for either transport. A full transport queue is
  // counted and reported by the USB output task instead of stretching the
  // sensor sampling interval silently.
  enqueueLatest(usbTxQueue, line, usbQueueDrops);
  if (bluetoothClientConnected) {
    enqueueLatest(bluetoothTxQueue, line, bluetoothQueueDrops);
  }
}

void printStatus(const char *position, uint8_t address, bool &initialized, unsigned long elapsedMs) {
  if (initialized && !respondsAsSupportedMpu(address)) {
    initialized = false;
  }
  const bool detected = initialized;
  char json[JSON_LINE_CAPACITY];
  const int length = snprintf(
      json, sizeof(json),
      "{\"type\":\"sensor_status\",\"sensor_position\":\"%s\",\"i2c_address\":\"0x%02X\",\"detected\":%s,\"elapsed_ms\":%lu}",
      position, address, detected ? "true" : "false", elapsedMs);
  if (length > 0 && static_cast<size_t>(length) < sizeof(json)) {
    enqueueJsonLine(json);
  }
}

void reportSensorStatus(unsigned long elapsedMs) {
  printStatus("bicep", BICEP_MPU6050_ADDRESS, bicepReady, elapsedMs);
  printStatus("forearm", FOREARM_MPU6050_ADDRESS, forearmReady, elapsedMs);
}

bool emitSample(
    uint8_t address, const char *position, unsigned long elapsedMs,
    uint32_t &sequenceCounter) {
  uint8_t data[14];
  if (!readRegisters(address, MPU6050_ACCEL_XOUT_H, data, sizeof(data))) {
    incrementCounter(sensorReadFailures);
    return false;
  }

  // This is the host-side read-completion timestamp for this sensor. Keep the
  // legacy loop elapsed_ms unchanged; the two reads remain sequential and this
  // does not claim the MPU internal registers were latched simultaneously.
  const uint32_t acquiredAtUs = static_cast<uint32_t>(micros());
  // Sequence advances after every successful acquisition, including packets
  // that may subsequently be dropped by an output queue.
  const uint32_t sequence = sequenceCounter++;

  const float ax = signedWord(data, 0) / ACCEL_LSB_PER_G;
  const float ay = signedWord(data, 2) / ACCEL_LSB_PER_G;
  const float az = signedWord(data, 4) / ACCEL_LSB_PER_G;
  const float gx = signedWord(data, 8) / GYRO_LSB_PER_DPS;
  const float gy = signedWord(data, 10) / GYRO_LSB_PER_DPS;
  const float gz = signedWord(data, 12) / GYRO_LSB_PER_DPS;

  char json[JSON_LINE_CAPACITY];
  const int length = snprintf(
      json, sizeof(json),
      "{\"type\":\"sample\",\"sensor_position\":\"%s\",\"i2c_address\":\"0x%02X\",\"elapsed_ms\":%lu,\"acquired_at_us\":%lu,\"sequence\":%lu,\"accel_g\":{\"x\":%.6f,\"y\":%.6f,\"z\":%.6f},\"gyro_dps\":{\"x\":%.6f,\"y\":%.6f,\"z\":%.6f}}",
      position, address, elapsedMs, static_cast<unsigned long>(acquiredAtUs),
      static_cast<unsigned long>(sequence), ax, ay, az, gx, gy, gz);
  if (length <= 0 || static_cast<size_t>(length) >= sizeof(json)) {
    incrementCounter(sensorReadFailures);
    return false;
  }

  enqueueJsonLine(json);
  return true;
}

void onMax30100BeatDetected();

bool initializeMax30100() {
  if (!takeI2cMutex(pdMS_TO_TICKS(20))) {
    enqueueUsbDiagnostic("MAX30100 at 0x%02X: initialization deferred (I2C bus busy)",
                         MAX30100_CONFIGURED_ADDRESS);
    return false;
  }

  // Establish the configured bus before calling MAX30100lib. Its PulseOximeter
  // API calls Wire.begin() without pin arguments; the installed ESP32 core
  // leaves an already-started bus on its existing pins. It also selects 400 kHz,
  // so restore the configured pins and 100 kHz speed after initialization.
  Wire.begin(I2C_SDA_PIN, I2C_SCL_PIN);
  Wire.setClock(100000);
  const bool detected = max30100.begin(PULSEOXIMETER_DEBUGGINGMODE_NONE);
  Wire.begin(I2C_SDA_PIN, I2C_SCL_PIN);
  Wire.setClock(100000);
  if (detected) {
    max30100.setOnBeatDetectedCallback(onMax30100BeatDetected);
    max30100LastBeatAt = 0;
  }
  giveI2cMutex();

  enqueueUsbDiagnostic("MAX30100 at 0x%02X: %s; HR/SpO2 are prototype estimates",
                       MAX30100_CONFIGURED_ADDRESS,
                       detected ? "detected and initialized" : "initialization failed; retrying");
  return detected;
}

void emitMax30100Packet(unsigned long now) {
  const unsigned long beatAgeMs = now - max30100LastBeatAt;
  const float heartRate = max30100.getHeartRate();
  const uint8_t spo2 = max30100.getSpO2();
  const bool recentBeat = max30100LastBeatAt != 0 &&
                          beatAgeMs <= MAX30100_VALID_BEAT_AGE_MS;
  max30100HeartRateValid = recentBeat && isfinite(heartRate) &&
                           heartRate >= 30.0f && heartRate <= 220.0f;
  // MAX30100lib defines a zero SpO2 result as invalid. A recent detected beat
  // and a bounded nonzero value are also required before reporting it.
  max30100Spo2Valid = recentBeat && spo2 >= 70 && spo2 <= 100;

  char heartRateValue[16];
  char spo2Value[8];
  if (max30100HeartRateValid) {
    snprintf(heartRateValue, sizeof(heartRateValue), "%.1f", heartRate);
  } else {
    strcpy(heartRateValue, "null");
  }
  if (max30100Spo2Valid) {
    snprintf(spo2Value, sizeof(spo2Value), "%u", static_cast<unsigned>(spo2));
  } else {
    strcpy(spo2Value, "null");
  }

  const bool valid = max30100HeartRateValid && max30100Spo2Valid;
  const char *quality = valid ? "valid_prototype_estimate"
                              : (recentBeat ? "library_or_range_invalid" : "waiting_for_recent_beat");
  char json[JSON_LINE_CAPACITY];
  const int length = snprintf(
      json, sizeof(json),
      "{\"type\":\"max30100_sample\",\"sensor_id\":\"MAX30100\",\"heart_rate_bpm\":%s,\"spo2_percent\":%s,\"timestamp_ms\":%lu,\"valid\":%s,\"heart_rate_valid\":%s,\"spo2_valid\":%s,\"signal_quality\":\"%s\"}",
      heartRateValue, spo2Value, static_cast<unsigned long>(now - startedAt),
      valid ? "true" : "false",
      max30100HeartRateValid ? "true" : "false",
      max30100Spo2Valid ? "true" : "false", quality);
  if (length > 0 && static_cast<size_t>(length) < sizeof(json)) {
    enqueueJsonLine(json);
  } else {
    incrementCounter(usbQueueDrops);
    if (bluetoothClientConnected) {
      incrementCounter(bluetoothQueueDrops);
    }
  }
}

void max30100Task(void *parameter) {
  (void)parameter;
  unsigned long lastReportAt = millis();
  lastMax30100HealthCheckAt = lastReportAt;

  for (;;) {
    const unsigned long now = millis();
    if (!max30100Ready) {
      if (now - lastMax30100InitAttemptAt >= MAX30100_RETRY_INTERVAL_MS) {
        lastMax30100InitAttemptAt = now;
        max30100Ready = initializeMax30100();
        if (max30100Ready) {
          lastMax30100HealthCheckAt = millis();
          max30100LastBeatAt = 0;
        }
      }
      vTaskDelay(pdMS_TO_TICKS(MAX30100_POLL_INTERVAL_MS));
      continue;
    }

    if (now - lastMax30100HealthCheckAt >= MAX30100_HEALTH_CHECK_INTERVAL_MS) {
      lastMax30100HealthCheckAt = now;
      if (!takeI2cMutex(pdMS_TO_TICKS(I2C_MUTEX_TIMEOUT_MS))) {
        vTaskDelay(pdMS_TO_TICKS(MAX30100_POLL_INTERVAL_MS));
        continue;
      }
      Wire.beginTransmission(MAX30100_CONFIGURED_ADDRESS);
      const bool acknowledged = Wire.endTransmission() == 0;
      giveI2cMutex();
      if (!acknowledged) {
        max30100Ready = false;
        max30100LastBeatAt = 0;
        lastMax30100InitAttemptAt = now;
        enqueueUsbDiagnostic(
            "MAX30100 at 0x%02X did not ACK; estimates suppressed; retrying",
            MAX30100_CONFIGURED_ADDRESS);
        continue;
      }
    }

    if (takeI2cMutex(pdMS_TO_TICKS(I2C_MUTEX_TIMEOUT_MS))) {
      // The library requires frequent update() calls to drain its FIFO and
      // maintain beat detection. This task stays independent from loop().
      max30100.update();
      giveI2cMutex();
    }

    const unsigned long reportNow = millis();
    if (reportNow - lastReportAt >= MAX30100_REPORT_INTERVAL_MS) {
      emitMax30100Packet(reportNow);
      lastReportAt = reportNow;
    }
    vTaskDelay(pdMS_TO_TICKS(MAX30100_POLL_INTERVAL_MS));
  }
}

void onMax30100BeatDetected() {
  max30100LastBeatAt = millis();
}

void usbOutputTask(void *parameter) {
  (void)parameter;
  bool hadClient = false;
  unsigned long lastDiagnosticAt = millis();
  uint32_t previousPassCount = 0;

  for (;;) {
    OutputLine line;
    if (xQueueReceive(usbTxQueue, &line, USB_TASK_RECEIVE_WAIT) == pdTRUE) {
      Serial.write(reinterpret_cast<const uint8_t *>(line.bytes), line.length);
    }

    const bool hasClient = bluetoothStarted && SerialBT.hasClient();
    bluetoothClientConnected = hasClient;
    if (hasClient != hadClient) {
      Serial.printf("Bluetooth SPP client %s.\n", hasClient ? "connected" : "disconnected");
      hadClient = hasClient;
    }

    const unsigned long now = millis();
    if (now - lastDiagnosticAt >= STATUS_INTERVAL_MS) {
      uint32_t currentPassCount = 0;
      uint32_t usbDrops = 0;
      uint32_t btDrops = 0;
      uint32_t btFailures = 0;
      uint32_t readFailures = 0;
      readDiagnosticCounters(currentPassCount, usbDrops, btDrops, btFailures, readFailures);
      const uint32_t passesPerInterval = currentPassCount - previousPassCount;
      previousPassCount = currentPassCount;
      Serial.printf(
          "Transport diagnostics (last %lu ms): sample passes/s=%.1f; USB queue drops=%lu; Bluetooth queue drops=%lu; Bluetooth write failures=%lu; sensor read failures=%lu\n",
          now - lastDiagnosticAt,
          1000.0f * passesPerInterval / (now - lastDiagnosticAt),
          static_cast<unsigned long>(usbDrops),
          static_cast<unsigned long>(btDrops),
          static_cast<unsigned long>(btFailures),
          static_cast<unsigned long>(readFailures));
      lastDiagnosticAt = now;
    }
  }
}

void bluetoothOutputTask(void *parameter) {
  (void)parameter;
  for (;;) {
    OutputLine line;
    if (xQueueReceive(bluetoothTxQueue, &line, portMAX_DELAY) != pdTRUE) {
      continue;
    }
    if (!SerialBT.hasClient()) {
      incrementCounter(bluetoothQueueDrops);
      continue;
    }

    // BluetoothSerial.write can wait for its own SPP queue. This task may wait;
    // the sensor acquisition loop only enqueues with a zero-tick timeout.
    const size_t written = SerialBT.write(
        reinterpret_cast<const uint8_t *>(line.bytes), line.length);
    if (written != line.length) {
      incrementCounter(bluetoothWriteFailures);
    }
  }
}
}  // namespace

void setup() {
  Serial.begin(SERIAL_BAUD_RATE);
  Serial.println("Starting dual-MPU6050 and MAX30100 reader with Bluetooth Classic SPP...");

  bluetoothStarted = SerialBT.begin(BLUETOOTH_DEVICE_NAME);
  Serial.printf(
      "Bluetooth Classic SPP %s; device name: %s\n",
      bluetoothStarted ? "started" : "FAILED to initialize",
      BLUETOOTH_DEVICE_NAME);

  usbTxQueue = xQueueCreate(OUTPUT_QUEUE_LENGTH, sizeof(OutputLine));
  bluetoothTxQueue = xQueueCreate(OUTPUT_QUEUE_LENGTH, sizeof(OutputLine));
  i2cMutex = xSemaphoreCreateMutex();
  if (usbTxQueue == nullptr || bluetoothTxQueue == nullptr || i2cMutex == nullptr) {
    Serial.println("ERROR: Could not allocate transport queues; sensor acquisition not started.");
    while (true) {
      delay(1000);
    }
  }

  if (xTaskCreate(usbOutputTask, "usbJsonTx", 4096, nullptr, 1, nullptr) != pdPASS ||
      xTaskCreate(bluetoothOutputTask, "btJsonTx", 4096, nullptr, 1, nullptr) != pdPASS) {
    Serial.println("ERROR: Could not start transport output tasks; sensor acquisition not started.");
    while (true) {
      delay(1000);
    }
  }

  Wire.begin(I2C_SDA_PIN, I2C_SCL_PIN);
  Wire.setClock(100000);
  delay(100);

  bicepReady = initializeSensor("bicep", BICEP_MPU6050_ADDRESS);
  forearmReady = initializeSensor("forearm", FOREARM_MPU6050_ADDRESS);
  startedAt = millis();
  lastSampleAt = startedAt;
  lastStatusAt = startedAt - STATUS_INTERVAL_MS;
  lastSensorInitAttemptAt = startedAt;
  lastMax30100InitAttemptAt = startedAt;

  max30100Ready = initializeMax30100();
  if (max30100Ready) {
    lastMax30100HealthCheckAt = millis();
  }
  if (xTaskCreate(max30100Task, "max30100Ppg", 8192, nullptr, 1, nullptr) != pdPASS) {
    Serial.println("ERROR: Could not start MAX30100 sampling task; MPU acquisition remains active.");
  }
}

void loop() {
  const unsigned long now = millis();
  const unsigned long elapsedMs = now - startedAt;

  if (now - lastStatusAt >= STATUS_INTERVAL_MS) {
    reportSensorStatus(elapsedMs);
    lastStatusAt = now;
  }

  retryFailedSensorInitialization(now);

  if (now - lastSampleAt >= SAMPLE_INTERVAL_MS) {
    // Use one elapsed time for both sensor reads in this pass. Output transport
    // happens on independent tasks, so a congested Bluetooth client cannot
    // block I2C acquisition.
    const unsigned long sampleElapsedMs = millis() - startedAt;
    if (bicepReady) {
      emitSample(BICEP_MPU6050_ADDRESS, "bicep", sampleElapsedMs, bicepSampleSequence);
    }
    if (forearmReady) {
      emitSample(FOREARM_MPU6050_ADDRESS, "forearm", sampleElapsedMs, forearmSampleSequence);
    }
    incrementCounter(samplePasses);
    lastSampleAt = now;
  }
  delay(1);
}
