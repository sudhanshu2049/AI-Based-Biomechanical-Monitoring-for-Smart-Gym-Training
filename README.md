# AI-Based Biomechanical Monitoring for Smart Gym Training

A starter workspace for collecting IMU and video data, analyzing movement, and
building biomechanical assessment tools.

## Getting started

1. Use Python 3.10 or later and create a virtual environment.
2. Install the Python dependencies:

   ```sh
   python -m pip install -r requirements.txt
   ```

3. Set the ESP32 serial port in `config.yaml` when hardware is connected.
4. Add recordings and datasets under `data/`. Generated data and model artifacts
   are ignored by Git by default.

The Python modules and ESP32 sketch are scaffolds; sensor protocols, exercise
definitions, and analysis behavior still need to be implemented for the target
hardware and use case.

## Project layout

- `firmware/esp32/`: ESP32 sensor-reader sketch and firmware configuration.
- `data/`: raw recordings, processed measurements, and curated datasets.
- `src/sensors/`: IMU and serial acquisition.
- `src/vision/`: video reading, pose estimation, and angle calculation.
- `src/preprocessing/`: cleaning, synchronization, and feature extraction.
- `src/biomechanics/`: calibration and movement assessment.
- `src/ml/`: model training, prediction, and evaluation.
- `src/dashboard/`: dashboard entry point, components, and visualizations.
- `models/`: locally generated or downloaded model artifacts.
- `notebooks/`: exploratory analysis.
- `tests/`: automated tests.
