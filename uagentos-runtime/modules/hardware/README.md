# Peripheral hardware experiment adapters

These adapters are extracted from the author's existing device integration
workspace. They do not include the GCC research runtime or residual calculation.
They are integration source, not a claim that physical tests were run this week.

| Adapter | Function | Requirements |
| --- | --- | --- |
| `adapters/phone_bridge.py` | Save and reload phone registration metadata | Writable local data directory; registration alone does not prove reachability |
| `adapters/home_assistant.py` | Read entity states and call an exposed REST service | `HOME_ASSISTANT_URL`, `HOME_ASSISTANT_TOKEN`, and an existing entity |
| `adapters/android_mihome.py` | Inspect authorized ADB devices, transfer an image and attempt app UI interaction | Local ADB, authorized Android phone and matching app UI |

Run imports from `uagentos-runtime`. For example:

```python
from modules.hardware.adapters.android_mihome import AndroidMiHomeAdapter
result = AndroidMiHomeAdapter().probe()
print(result)
```

The Android print method sends files and taps app buttons: invoke only for an
intended device operation. `interaction_attempted` is not confirmed printing.
The default UI labels are an experimental app-specific example, not a general
agent reasoning policy. Package names and labels can be configured. Some app
versions reject file URIs; no universal compatibility is claimed.

The phone registry is a single-process local experiment store, not an
authenticated device discovery service. Home Assistant service calls can change
device state. Credentials and runtime output belong in local storage.

Related `modules/device_fabric/stream_bridge.py` parses numeric device output,
debounces threshold transitions, and supervises configured subprocess streams.
It consumes trusted local YAML commands. This is an observation utility, not a
GCC recovery policy. The supplied tests cover parsing and threshold episodes;
subprocess restart behavior and physical devices have not been validated here.

Software-only checks from `uagentos-runtime`:

```bash
python -m pip install pyyaml pytest
python -m pytest tests/test_endpoint_stream_bridge.py tests/test_hardware_adapters_offline.py
```

Publication changes: remove a personal handset label, bound ADB subprocess calls,
and distinguish attempted UI interaction from confirmed physical completion.
Existing integration source follows the repository license; no external SDK
source or private credentials are bundled in this extraction.
