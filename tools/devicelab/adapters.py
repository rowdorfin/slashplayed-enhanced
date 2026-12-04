"""Device discovery adapters. Physical hardware has not been validated."""
from abc import ABC, abstractmethod
import importlib


class UnavailableError(RuntimeError):
    pass


class DeviceAdapter(ABC):
    @abstractmethod
    async def list_devices(self):
        """Return device identifiers."""

    @abstractmethod
    async def identify(self, identifier):
        """Return identifier, product model, and iOS version."""


class MockAdapter(DeviceAdapter):
    def __init__(self, devices):
        self.devices = devices

    async def list_devices(self):
        return sorted(self.devices)

    async def identify(self, identifier):
        return {"identifier": identifier, **self.devices[identifier]}


class PyMobileDevice3Adapter(DeviceAdapter):
    """Uses the async upstream API; pairing and real devices are unverified."""
    @staticmethod
    def _module(name):
        try:
            return importlib.import_module(name)
        except ImportError as error:
            raise UnavailableError("pymobiledevice3 indisponível") from error

    async def list_devices(self):
        usbmux = self._module("pymobiledevice3.usbmux")
        return [device.serial for device in await usbmux.list_devices()]

    async def identify(self, identifier):
        lockdown = self._module("pymobiledevice3.lockdown")
        async with await lockdown.create_using_usbmux(serial=identifier, autopair=False) as client:
            values = client.all_values
            return {"identifier": identifier, "model": values.get("ProductType"),
                    "ios_version": values.get("ProductVersion")}
