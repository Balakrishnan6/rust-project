import unittest
from types import SimpleNamespace
from unittest.mock import patch

import monitor


class MonitorTests(unittest.TestCase):
    @patch("monitor.psutil.net_io_counters")
    @patch("monitor.psutil.sensors_battery")
    @patch("monitor.shutil.disk_usage")
    @patch("monitor.psutil.virtual_memory")
    @patch("monitor.psutil.cpu_percent")
    def test_system_sample_contains_selected_metrics(
        self, cpu_percent, virtual_memory, disk_usage, sensors_battery, net_io_counters
    ):
        cpu_percent.return_value = 23.5
        virtual_memory.return_value = SimpleNamespace(percent=62.0, used=620, total=1000)
        disk_usage.return_value = SimpleNamespace(used=700, total=1500)
        sensors_battery.return_value = SimpleNamespace(percent=81, power_plugged=True)
        net_io_counters.return_value = SimpleNamespace(bytes_sent=1200, bytes_recv=3400)

        sample = monitor.sample_system_metrics()

        self.assertEqual(sample["cpu_percent"], 23.5)
        self.assertEqual(sample["memory_used_bytes"], 620)
        self.assertEqual(sample["battery_percent"], 81)
        self.assertTrue(sample["battery_plugged"])
        self.assertEqual(sample["disk_used_bytes"], 700)
        self.assertEqual(sample["network_sent_total"], 1200)
        self.assertEqual(sample["network_received_total"], 3400)
        self.assertIsNotNone(sample["sampled_at"].tzinfo)

    @patch("monitor.psutil.sensors_battery", return_value=None)
    @patch("monitor.psutil.net_io_counters", return_value=None)
    @patch("monitor.shutil.disk_usage", return_value=SimpleNamespace(used=0, total=100))
    @patch("monitor.psutil.virtual_memory", return_value=SimpleNamespace(percent=0, used=0, total=0))
    @patch("monitor.psutil.cpu_percent", return_value=0)
    def test_optional_battery_and_network_metrics_are_explicitly_unavailable(
        self, _cpu, _memory, _disk, _network, _battery
    ):
        sample = monitor.sample_system_metrics()

        self.assertIsNone(sample["battery_percent"])
        self.assertIsNone(sample["battery_plugged"])
        self.assertEqual(sample["network_sent_total"], 0)
        self.assertEqual(sample["network_received_total"], 0)


if __name__ == "__main__":
    unittest.main()
