# Home Panel Core

Shared Python package for Home Panel firmware tools and the Home Assistant
companion. This repository is the canonical source for models/profiles,
resolved-style validation, no-scroll row planning, canonical JSON, the bounded
configuration client/protocol and the browser's immutable room/action/sensor draft logic.

Python >=3.13. No Home Assistant, ESPHome, YAML, templates or hardware dependency
is needed. The optional `http` extra supplies aiohttp for standalone HTTP use;
HA supplies its own shared session. The transport is read/check-only by default.
Separate explicit opt-ins support guarded candidate Send and Apply, never
household services. Send does not apply; an Apply receipt is not proof of
activation. See [Send](docs/CANDIDATE_SEND.md) and [Apply](docs/CANDIDATE_APPLY.md).

## Build And Test

Node >=20 is required for the shared JS draft tests; CI checks its presence so
that those cases cannot silently skip. No browser is required by core tests.

```sh
python -m venv .venv
.venv/bin/python -m pip install setuptools wheel
.venv/bin/python -m pip wheel --no-deps --no-build-isolation --wheel-dir dist .
.venv/bin/python -m pip install --no-deps dist/home_panel_core-0.1.10.dev0-py3-none-any.whl
.venv/bin/python -m unittest discover -s tests -v
# Optional loopback HTTP tests:
.venv/bin/python -m pip install '.[http]'
PANEL_CONFIG_HTTP_TEST=1 .venv/bin/python -m unittest discover -s tests -v
```

Consumers install a pinned wheel, not a relative source path or Git submodule.
The HA release builder bundles this exact wheel so installation needs neither
PyPI publication nor sibling checkouts. Generated release copies are not edited.
Use `home_panel_core.asset_path("runtime-draft.mjs")` for the shared JS asset.

`home_panel_core.testing` contains only synthetic wire data and a fake transport
for downstream acceptance. Its fixed IDs/key are test fixtures, not credentials.
The firmware repository retains native C++/LVGL cross-language acceptance.

## Compatibility

The host validation report separates logical `bindings` (entity/attribute
sources) from `flash_bindings` (model capacity of a room-only document). The
flash decoder counts ordinary light and climate widgets by entity and
includes auxiliary appliance attributes. Candidate Send checks that count
against `entity_bindings` and still requires the advertised widget
capabilities. It does not estimate physical Native API subscriptions.

Development `0.1.10.dev0` accepts a decimal string in `scale` for explicitly
numeric readings in a normalized room socket profile. For example, use
`"0.125"` or `"1"` rather than JSON floating-point values in future device
payloads. `runtime_model.socket_wire.encode_socket_scale` produces the form:
at most 64 ASCII characters, no exponent, sign or redundant zeros, and a
positive normal binary32 result. Legacy numerical scales still parse for
local modeling and their canonical JSON bytes are not rewritten. Static YAML
continues to use numbers. The existing device capability and consumer pins
do not change in this development step.

[Core 0.1.9](https://github.com/int0x19/home-panel-core/releases/tag/0.1.9)
adds the JSON climate profile. The
editor and candidate client require `climate-json-readback.v1` from the
panel. The document uses `widget.climate` with an entity ID, label and
optional temperature unit. It sends no climate commands and keeps the
legacy static profile available for offline modeling only.

Core 0.1.5 permits guarded Send, Apply and backup staging for one
compiled read-only RGB/Kelvin light only when the panel advertises both
`validation.read_only_light` and `light-readback-write.v1`. An inventory
without the marker remains draft-only (the 0.1.4 contract). Runtime schema
v1 keeps `widget.light` in the document. The marker belongs only in
capability metadata and does not authorize a second light, a different
entity/range or physical light commands. Core 0.1.6 also recognizes
`light-runtime-source.v1` alongside that marker. It permits one other
`light.*` source with ordered Kelvin bounds within 1000..40000, preserves
the exact compiled profile for its ID, and keeps the one-tile and
read-only constraints. These transport markers do not belong in document
`requires`.

Development Core 0.1.7 recognizes `light-mixed-sources.v1` only with both
older light markers and the compiled profile. Send, Apply and backup staging
then allow the compiled light and one alternate, with identical profiles
for repeats on different room pages. Each source counts once against the
native binding budget despite its five attributes. The shared browser draft
asset applies the same source, room and repeat rules while editing and
checking write readiness. Without the new marker, the one-placement
contract still applies. Existing releases retain their original pins.

Development 0.1.3 makes existing `binary_sensor.*` status widgets editable in
shared drafts when the target advertises `widget.status`. The JSON schema and
transport are unchanged.

Core 0.1.2 adds [shared numeric-sensor/group edits](docs/SENSOR_DRAFT.md),
including mixed-row fit guards. It keeps schema/protocol v1, does not advertise
new device capabilities. Its subsequent candidate Send slice adds only guarded
Upload and exact readback. The subsequent HA companion source exposes it through
its administrator backend/editor with a one-use imported baseline and checked
digest; Apply and physical acceptance remain separate.
The same unpublished development version now recognizes the firmware's explicit
[readings preview profile](docs/READINGS_COMPATIBILITY.md), without granting
management, asset or dispatch permissions. Legacy SD/action negotiation stays
supported; firmware/device acceptance is independent of this client support.

Core 0.1.1 adds read/check compatibility with the deployed internal-flash
configuration storage. Flash pairing/export no longer requires an SD card;
legacy SD status is still supported. See [flash compatibility](docs/FLASH_COMPATIBILITY.md).

Package releases and logical JSON schema versions are independent. Version
0.1.0 preserves schema/protocol v1 and the previous canonical encoding. HA host
validation is not a certificate of current ESP32 assets, memory, authority or
deployment readiness. Keep per-device negotiation and validation gates.

## Provenance

Extracted from `esp32panel` commit `b72b70f` on 2026-11-07. The initial Git
history is the subtree of `custom_components/home_panel/panel_config`; earlier
history before those models moved from scripts remains in the firmware repo.
The shared JS and synthetic acceptance fixtures were transferred in this split.
The public GitHub origin is `https://github.com/int0x19/home-panel-core.git`.
Published HA 0.1.1, 0.1.2 and 0.1.3 bundle their corresponding core versions.
The [HA 0.1.3 release](https://github.com/int0x19/home-panel-ha/releases/tag/0.1.3)
contains the exact Core commit pinned in its `core-source.json`.
No separate PyPI publication is required.

## GitHub Distribution

The GitHub repository is `int0x19/home-panel-core`. This library is **not** a
Marketplace integration. Users install `home-panel-ha`, whose release bundles
the pinned core automatically, without PyPI or an extra Marketplace entry.

The package workflow builds/tests a wheel on pushes and pull requests. A tag
matching `project.version` exactly (initially `0.1.0`, without a `v` prefix)
prepares a **draft**, not published, GitHub release with the wheel attached.
Review licensing and release notes before publishing. No PyPI credentials or
publication are required. The HA repository locks the source commit separately
in `core-source.json`; update that lock explicitly when upgrading core.

## License

Apache-2.0; see [LICENSE](LICENSE). Copyright 2026 Denis and contributors.

Split acceptance: 34 installed-wheel tests pass, including loopback HTTP.
Firmware consumers also pass their native C++/LVGL parity checks; HA source and
the self-contained release ZIP are tested in the separate companion repository.

Flash compatibility acceptance: 39 installed-wheel tests pass, including
loopback HTTP, explicit profile validation and export without SD. A read-only
snapshot also passes against the deployed flash-confirmed ESP32. No OTA or
configuration/device command was performed for that snapshot.

Shared sensor-draft acceptance: 49 source tests pass, including the ten
Node-driven draft cases and loopback HTTP. Device-family acceptance and
downstream HA/native rendering checks are separate consumer gates.
The subsequent consumer checks pass 212 HA tests and actual Linux C++/LVGL
sensor-edit acceptance, including the browser-exported JSON. Core 0.1.2
remains a local development version, not a published Marketplace upgrade.
