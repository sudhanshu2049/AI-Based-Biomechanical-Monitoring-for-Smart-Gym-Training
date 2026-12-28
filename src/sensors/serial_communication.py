"""Serial line transport for the ESP32 IMU newline-delimited JSON stream."""


def iter_serial_lines(port, baud_rate=115200, timeout=1.0):
    """Open a serial port and yield decoded lines until interrupted.

    The port is opened only when this generator is iterated. Importing this
    module and running offline parser checks never touches a COM device.
    """
    import serial

    with serial.Serial(port=port, baudrate=baud_rate, timeout=timeout) as connection:
        connection.reset_input_buffer()
        while True:
            raw_line = connection.readline()
            if raw_line:
                yield raw_line.decode("utf-8", errors="replace").strip()
