"""Exercise real connector code without starting Home Assistant or a vacuum."""

import asyncio
import importlib
import sys
import threading
import types
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock


# The connector itself has no HA dependency. Skip the integration's HA-only
# package initializer while importing its real modules and parser dependencies.
PACKAGE = "custom_components.xiaomi_cloud_map_extractor"
package = types.ModuleType(PACKAGE)
package.__path__ = [str(Path(__file__).resolve().parents[1] / "custom_components" / "xiaomi_cloud_map_extractor")]
sys.modules.setdefault(PACKAGE, package)
connector_module = importlib.import_module(f"{PACKAGE}.connector")
roborock_module = importlib.import_module(f"{PACKAGE}.connector.vacuums.vacuum_roborock")
Connector = connector_module.XiaomiCloudMapExtractorConnector
Roborock = roborock_module.RoborockCloudVacuum


class NonblockingVacuumTests(unittest.IsolatedAsyncioTestCase):
    def connector(self, vacuum=None):
        connector = Connector.__new__(Connector)
        connector._forced_refresh = False
        connector._auto_update = True
        connector._vacuum_connector = vacuum
        connector._map_cache = object()
        connector._get_map = AsyncMock()
        return connector

    async def assert_loop_responsive(self, operation, invoke, result=None, error=None):
        entered = threading.Event()
        release = threading.Event()
        loop_thread = threading.get_ident()
        worker_threads = []

        def blocking_call():
            worker_threads.append(threading.get_ident())
            entered.set()
            if not release.wait(2):
                raise AssertionError("Blocking request ran on the event loop")
            if error is not None:
                raise error
            return result

        operation.side_effect = blocking_call
        task = asyncio.create_task(invoke())
        try:
            async with asyncio.timeout(1):
                while not entered.is_set():
                    await asyncio.sleep(0.001)
            self.assertFalse(task.done())
            self.assertNotEqual(worker_threads, [loop_thread])
            # This callback must execute while the simulated socket is blocked.
            heartbeat = asyncio.get_running_loop().create_future()
            asyncio.get_running_loop().call_soon(heartbeat.set_result, True)
            self.assertTrue(await heartbeat)
        finally:
            release.set()
            await asyncio.gather(task, return_exceptions=True)
        return task.result()

    async def test_status_timeout_does_not_block_event_loop(self):
        vacuum = Roborock.__new__(Roborock)
        vacuum._vacuum = types.SimpleNamespace(status=Mock())
        vacuum._off_counter = 0
        connector = self.connector(vacuum)
        result = await self.assert_loop_responsive(
            vacuum._vacuum.status, connector.get_data,
            error=roborock_module.DeviceException("No response from the device"),
        )
        self.assertIs(result, connector._map_cache)
        connector._get_map.assert_not_awaited()

    async def test_moving_vacuum_updates_map(self):
        vacuum = Roborock.__new__(Roborock)
        vacuum._vacuum = types.SimpleNamespace(status=Mock())
        vacuum._off_counter = 0
        connector = self.connector(vacuum)
        await self.assert_loop_responsive(
            vacuum._vacuum.status, connector.get_data,
            result=types.SimpleNamespace(state_code=5),
        )
        connector._get_map.assert_awaited_once()

    async def test_disabled_auto_update_never_polls_device(self):
        class UnreachableVacuum:
            @property
            def should_update_map(self):
                raise AssertionError("Disabled updates must not poll the vacuum")

        connector = self.connector(UnreachableVacuum())
        connector.set_auto_updating(False)
        self.assertIs(await connector.get_data(), connector._map_cache)
        connector._get_map.assert_not_awaited()

    async def test_disabled_auto_update_does_not_initialize_device(self):
        connector = self.connector()
        connector.set_auto_updating(False)
        await connector.get_data()
        connector._get_map.assert_not_awaited()

    async def test_forced_refresh_works_once_when_auto_update_disabled(self):
        connector = self.connector()
        connector.set_auto_updating(False)
        connector.force_refresh()
        await connector.get_data()
        await connector.get_data()
        connector._get_map.assert_awaited_once()

    async def test_first_refresh_initializes_device(self):
        connector = self.connector()
        await connector.get_data()
        connector._get_map.assert_awaited_once()

    async def test_invalid_token_error_is_preserved(self):
        vacuum = Roborock.__new__(Roborock)
        vacuum._vacuum = types.SimpleNamespace(
            status=Mock(side_effect=roborock_module.DeviceException("Invalid token"))
        )
        connector = self.connector(vacuum)
        with self.assertRaises(roborock_module.InvalidDeviceTokenException):
            await connector.get_data()

    async def test_docked_vacuum_stops_polling_maps_after_grace_period(self):
        vacuum = Roborock.__new__(Roborock)
        vacuum._vacuum = types.SimpleNamespace(status=Mock(return_value=types.SimpleNamespace(state_code=8)))
        vacuum._off_counter = 0
        connector = self.connector(vacuum)
        for _ in range(roborock_module.OFF_UPDATES + 1):
            await connector.get_data()
        self.assertEqual(connector._get_map.await_count, roborock_module.OFF_UPDATES)

    async def test_map_request_does_not_block_event_loop(self):
        vacuum = Roborock.__new__(Roborock)
        vacuum._vacuum = types.SimpleNamespace(map=Mock())
        vacuum._backoff = types.SimpleNamespace(reset=Mock(), sleep=AsyncMock())
        result = await self.assert_loop_responsive(
            vacuum._vacuum.map, vacuum.get_map_name, result=["map-name"],
        )
        self.assertEqual(result, "map-name")

    async def test_map_retry_behaviour_is_preserved(self):
        vacuum = Roborock.__new__(Roborock)
        vacuum._vacuum = types.SimpleNamespace(map=Mock(side_effect=[["retry"], ["map-name"]]))
        vacuum._backoff = types.SimpleNamespace(reset=Mock(), sleep=AsyncMock())
        self.assertEqual(await vacuum.get_map_name(), "map-name")
        self.assertEqual(vacuum._vacuum.map.call_count, 2)

    async def test_map_timeout_keeps_retry_limit(self):
        vacuum = Roborock.__new__(Roborock)
        vacuum._vacuum = types.SimpleNamespace(
            map=Mock(side_effect=roborock_module.DeviceException("No response"))
        )
        vacuum._backoff = types.SimpleNamespace(reset=Mock(), sleep=AsyncMock())
        self.assertEqual(await vacuum.get_map_name(), "retry")
        self.assertEqual(vacuum._vacuum.map.call_count, 10)


if __name__ == "__main__":
    unittest.main()
