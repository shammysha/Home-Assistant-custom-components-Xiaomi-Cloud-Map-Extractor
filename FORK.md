# Nonblocking vacuum I/O

This fix is based on upstream's `dev_extracted_libraries` branch (the
`v3.0.0-alpha-24` source tree), rather than the legacy `master` implementation.

Some vacuum connectors query miIO synchronously in `should_update_map`.
A missing or unreachable vacuum could therefore freeze Home Assistant's
event loop until the socket retries timed out. The async connector now
evaluates this property in an executor using `asyncio.to_thread`. Roborock's
map-name request is also executed in a worker thread.

Disabling automatic updates skips the status query entirely. A forced refresh
still works while automatic updates are disabled. Existing moving/docked
decisions, invalid-token errors and map retry behaviour are preserved.

## Validation

With the manifest's requirements plus `aiohttp`, `tzlocal` and
`protobuf==3.20.3` (needed by the Ijai parser) installed:

```sh
python -m unittest discover -s tests -v
```

The tests use the real connector classes with fake devices. They hold a
synchronous request open while asserting that an event-loop callback can run,
then verify timeout handling, retries, disabled updates and forced refreshes.
No physical device or running Home Assistant is required.

Publishing this branch does not install it into Home Assistant. An installation
or release should retain the alpha branch's configuration format and use the
fork's matching source branch; the legacy `master` branch is a different version.
