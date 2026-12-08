# Smart Home Control Skill

## Intent

Accept a user's natural-language goal about a home device, select a registered tool, execute it on the current device endpoint, and answer with the observed result.

## Available Tools

- `light.set`: turn a room light on or off.
- `environment.read`: read temperature and humidity for a room.
- `device.status`: inspect endpoint health, network, and task state.
- `device.time.sync`: align the embedded endpoint clock with the housekeeper clock.
- `communication.audio.speak`: speak a short household message through an available room speaker.
- `communication.notification.enqueue`: queue a durable owner-facing notification.
- `output.print.image`: prepare a physical image output task when a photo printer endpoint is available.

## Policy

- Prefer a concrete device action over a generic explanation when the user asks to control a device.
- If a room is omitted, use `客厅` as the default room.
- If the requested capability is absent, return a clear unsupported-capability observation instead of pretending the device acted.
- Treat the endpoint transport as replaceable. ADB, UART, TCP, BLE, and native OpenVela tool calls are different bindings of the same capability model.
- Do not assume a product brand is the capability. A Xiaomi speaker, a Windows audio endpoint, or a future Matter speaker can all satisfy `communication.audio.speak`.
- For interactive speech requests, confirm that the target audio endpoint is selected before returning success.
- For continuous monitoring events, prefer nonblocking local cues plus durable notification records.

## Multi-Step Scenes

### Morning Environment Briefing

Trigger:

- user asks "早上状态怎么样", "现在家里适合开窗吗", or a scheduled 08:00 household briefing fires.

Plan:

1. Call `environment.read` for the default room.
2. If board time is invalid or stale, call `device.time.sync`.
3. Summarize temperature, humidity, and endpoint health.
4. If a room speaker is available, call `communication.audio.speak` with the short summary.
5. If an owner notification endpoint is configured, enqueue a durable message.

### Presence Alert

Trigger:

- a camera or sensing endpoint emits a person/presence event.

Plan:

1. Treat the sensing result as evidence, not final truth.
2. Route an immediate nonblocking local audio cue to a room speaker.
3. If identity assessment is available, wait for the identity-aware episode before sending the durable notification.
4. Include the key observation and evidence path when notifying the owner.
5. Apply cooldown by episode identity, not by raw frame count.

### Photo Output

Trigger:

- user asks to print a photo, or a camera/phone endpoint shares an image that should become a physical artifact.

Plan:

1. Resolve the image reference from the event or user message.
2. Check for an endpoint with `output.print.image`.
3. If no print-capable endpoint is online, keep the task as pending and report the missing transport.
4. When the endpoint becomes available, bind the concrete protocol adapter and execute the print action.
