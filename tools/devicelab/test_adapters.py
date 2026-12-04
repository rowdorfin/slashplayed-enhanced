import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from adapters import MockAdapter, PyMobileDevice3Adapter, UnavailableError


class AdapterTests(unittest.TestCase):
    def test_mock(self):
        adapter = MockAdapter({"device": {"model": "iPad", "ios_version": "18"}})
        self.assertEqual(asyncio.run(adapter.list_devices()), ["device"])
        self.assertEqual(asyncio.run(adapter.identify("device"))["model"], "iPad")

    def test_missing_dependency(self):
        with patch("adapters.importlib.import_module", side_effect=ImportError):
            with self.assertRaises(UnavailableError):
                asyncio.run(PyMobileDevice3Adapter().list_devices())

    def test_real_adapter_with_simulated_api(self):
        client = SimpleNamespace(all_values={"ProductType": "iPad14,1", "ProductVersion": "18.0"})
        class Context:
            async def __aenter__(self): return client
            async def __aexit__(self, *args): pass
        usbmux = SimpleNamespace(list_devices=AsyncMock(return_value=[SimpleNamespace(serial="id")]))
        lockdown = SimpleNamespace(create_using_usbmux=AsyncMock(return_value=Context()))
        with patch("adapters.importlib.import_module", side_effect=lambda name: usbmux if name.endswith("usbmux") else lockdown):
            adapter = PyMobileDevice3Adapter()
            self.assertEqual(asyncio.run(adapter.list_devices()), ["id"])
            self.assertEqual(asyncio.run(adapter.identify("id")),
                             {"identifier": "id", "model": "iPad14,1", "ios_version": "18.0"})
            lockdown.create_using_usbmux.assert_awaited_once_with(serial="id", autopair=False)


if __name__ == "__main__":
    unittest.main()
