"""Device discovery adapters. Physical hardware has not been validated."""
from abc import ABC, abstractmethod
import asyncio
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

    async def collect(self, identifier, path, seconds):
        (path / "syslog.txt").write_text("mock syslog\n", encoding="utf-8")
        for kind in ("crash", "jetsam"):
            (path / kind).mkdir()
            (path / kind / "mock.ips").write_text(kind, encoding="utf-8")

    async def check_services(self, identifier):
        return {"syslog": "mock", "crash_reports": "mock"}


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

    async def collect(self, identifier, path, seconds):
        if seconds <= 0:
            raise ValueError("seconds must be positive")
        lockdown = self._module("pymobiledevice3.lockdown")
        trace = self._module("pymobiledevice3.services.os_trace")
        crash = self._module("pymobiledevice3.services.crash_reports")
        async with await lockdown.create_using_usbmux(serial=identifier, autopair=False) as client:
            async with trace.OsTraceService(client) as service:
                async def stream():
                    with (path / "syslog.txt").open("w", encoding="utf-8") as output:
                        async for entry in service.syslog():
                            output.write(str(entry.message) + "\n")
                try:
                    await asyncio.wait_for(stream(), timeout=seconds)
                except asyncio.TimeoutError:
                    pass
            async with crash.CrashReportsManager(client) as reports:
                for kind, pattern in (("crash", r"(?i)^(?!jetsam).*(\.ips|\.crash)$"),
                                      ("jetsam", r"(?i)^jetsam.*")):
                    destination = path / kind
                    destination.mkdir()
                    await reports.pull(str(destination), erase=False, match=pattern, progress_bar=False)

    async def check_services(self, identifier):
        lockdown = self._module("pymobiledevice3.lockdown")
        trace = self._module("pymobiledevice3.services.os_trace")
        crash = self._module("pymobiledevice3.services.crash_reports")
        result = {}
        async with await lockdown.create_using_usbmux(serial=identifier, autopair=False) as client:
            for name, factory in (("syslog", trace.OsTraceService), ("crash_reports", crash.CrashReportsManager)):
                try:
                    async with factory(client) as service:
                        if name == "crash_reports":
                            await service.ls()
                    result[name] = "available"
                except Exception as error:
                    result[name] = "unavailable: " + type(error).__name__
        return result
