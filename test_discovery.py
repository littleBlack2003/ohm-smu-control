"""V1 发现与连接的离线测试，不访问系统串口。"""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import smu_device as sd


IDN = "uSMU version 1.0 ID:123"
OTHER = "uSMU version 1.0 ID:-456"


def port(device="COM3", sn="A", vid=0x0483, pid=0x5740):
    return SimpleNamespace(device=device, serial_number=sn, vid=vid, pid=pid,
                           description="USB Serial Port")


def reply(text):
    data = (text + "\n").encode("ascii").ljust(64, b"\0")
    ser = Mock(in_waiting=len(data))
    ser.read.return_value = data
    return ser


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        ports = patch.object(sd.list_ports, "comports", return_value=[port()])
        serial = patch.object(sd.serial, "Serial", return_value=reply(IDN))
        self.ports = ports.start()
        self.serial = serial.start()
        self.addCleanup(ports.stop)
        self.addCleanup(serial.stop)

    def assert_idn_only(self, ser):
        sent = b"".join(c.args[0] for c in ser.write.call_args_list)
        self.assertEqual(sent.splitlines(), [b"*IDN?"])

    def test_enumerate_without_probe(self):
        result = sd.discover_ports(probe=False)
        self.serial.assert_not_called()
        self.assertIsInstance(result, tuple)
        info, = result
        self.assertIsInstance(info, sd.PortInfo)
        self.assertEqual((info.device, info.serial_number), ("COM3", "A"))
        self.assertFalse(info.idn)

    def test_probe_only_matching_usb_id(self):
        self.ports.return_value = [port(), port("COM4", "B", vid=0x1234),
                                   port("COM5", "C", pid=0x1234),
                                   port("COM6", None, None, None)]
        result = sd.discover_ports()
        self.assertCountEqual([p.device for p in result], ["COM3", "COM4", "COM5", "COM6"])
        for p in result:
            if p.device == "COM3":
                self.assertEqual(p.idn, IDN)
            else:
                self.assertFalse(p.idn)
        self.serial.assert_called_once()
        call = self.serial.call_args
        self.assertEqual(call.args[0] if call.args else call.kwargs["port"], "COM3")
        self.assert_idn_only(self.serial.return_value)
        self.serial.return_value.close.assert_called()

    def test_reuse_requires_same_port_and_serial_number(self):
        previous = sd.discover_ports()
        self.serial.reset_mock()
        self.ports.return_value = [port()]
        self.assertEqual(sd.discover_ports(previous=previous)[0].idn, IDN)
        self.serial.assert_not_called()
        for changed in (port(sn="B"), port("COM4")):
            with self.subTest(port=changed):
                self.ports.return_value = [changed]
                self.serial.return_value = reply(OTHER)
                self.assertEqual(sd.discover_ports(previous=previous)[0].idn, OTHER)
                self.assert_idn_only(self.serial.return_value)

    def test_failed_probe_keeps_unconfirmed_port(self):
        for response in (sd.serial.SerialException("busy"), reply("*IDN?"),
                         reply("uSMU version 2.0 ID:123")):
            with self.subTest(response=response):
                self.serial.side_effect = [response]
                info, = sd.discover_ports()
                self.assertEqual(info.device, "COM3")
                self.assertFalse(info.idn)
                self.assertEqual(sd.discover_ports(previous=(info,)), (info,))
                if not isinstance(response, Exception):
                    self.assert_idn_only(response)
                    response.close.assert_called()

    def test_open_matching_v1(self):
        self.serial.return_value = ser = reply(OTHER)
        dev, idn = sd.open_v1("COM3", expected_idn=OTHER)
        self.addCleanup(dev.close)
        self.assertEqual(idn, OTHER)
        ser.close.assert_not_called()
        self.assert_idn_only(ser)

    def test_connection_disables_output_without_restoring_voltage(self):
        dev, _ = sd.open_v1("COM3", IDN)
        self.addCleanup(dev.close)
        dev.initialize_session(25)
        commands = [call.args[0].strip() for call in dev.ser.write.call_args_list]
        self.assertEqual(commands, [b"*IDN?", b"CH1:DIS", b"CH1:OSR 25"])
        self.assertFalse(dev.output_on)

    def test_open_failure_closes_serial(self):
        broken = reply(IDN)
        broken.read.side_effect = sd.serial.SerialException("disconnected")
        for ser, expected in [(broken, None), (reply("*IDN?"), None),
                              (reply("uSMU version 1.1 ID:123"), None),
                              (reply("uSMU version 1.0 ID:SIMULATOR"), None),
                              (reply("uSMU version 1.0 ID:123abc"), None),
                              (reply(IDN), OTHER)]:
            with self.subTest(response=ser.read.return_value, expected=expected):
                self.serial.return_value = ser
                with self.assertRaises(sd.SMUError):
                    sd.open_v1("COM3", expected_idn=expected)
                ser.close.assert_called()
                self.assert_idn_only(ser)

    def test_builtin_simulators(self):
        for name in ("SIM", "SIM-PV"):
            with self.subTest(port=name):
                dev, idn = sd.open_v1(name)
                self.addCleanup(dev.close)
                self.assertIn("SIMULATOR", idn)
        self.serial.assert_not_called()


if __name__ == "__main__":
    unittest.main()
