# SmartTag Presence

[![Validate](https://github.com/kiwizznz/ha-smarttag-presence/actions/workflows/validate.yml/badge.svg)](https://github.com/kiwizznz/ha-smarttag-presence/actions/workflows/validate.yml)
[![HACS Custom](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://hacs.xyz/docs/faq/custom_repositories/)

A Home Assistant custom integration that recognises your own Samsung Galaxy SmartTags (SmartTag,
SmartTag+, SmartTag2) through Home Assistant's Bluetooth adapters and ESPHome Bluetooth proxies.
It never contacts SmartThings or any other cloud service: you copy each tag's keys in once, and
everything after that is local.

A SmartTag changes its Bluetooth address and broadcast ID every 15 minutes, so no stock
integration can follow it. However, the tag's SmartThings record contains the keys it uses to make
those IDs. This integration rebuilds the tag's pool of IDs from those keys and also checks each
broadcast's signature, so it can pick out your tag among everyone else's.

Method: Yu et al., *Privacy Analysis of Samsung's Crowd-Sourced Bluetooth Location Tracking System*,
USENIX Security 2024, §3.1 and §3.3, and the uTag wiki
(https://github.com/KieronQuinn/uTag/wiki/BLE-Privacy-ID).

## What each tag gets

| Entity | What it shows |
| --- | --- |
| `binary_sensor.<tag>` (presence) | `on` as soon as any scanner hears the tag. `off` once it hasn't been heard for the away time (default 10 minutes). |
| `sensor.<tag>_battery_level` | `very_low`, `low`, `medium` or `full`. The tag broadcasts only these four levels, not a percentage. |
| `binary_sensor.<tag>_battery` | `on` when the battery level is low or very low. |
| `sensor.<tag>_heard_by` | The area of the scanner that hears the tag best (for example "Garage"), or the scanner's name if it has no area. |
| `sensor.<tag>_tag_state` | Whether the tag is connected to a phone or separated from its owner (just separated, separated, or separated for over a day). |
| `sensor.<tag>_last_seen` | When the tag was last heard, to the minute. |
| `sensor.<tag>_signal_strength` | RSSI in dBm. Disabled by default because it changes constantly. |

The broadcast doesn't contain a battery percentage, button presses, a location or motion. Button
presses only reach a phone over a connection to the tag, which this integration doesn't make.

## Install

### With HACS

1. In Home Assistant, open **HACS**, then the **⋮** menu > **Custom repositories**.
2. Add `https://github.com/kiwizznz/ha-smarttag-presence` with the type **Integration**.
3. Search HACS for **SmartTag Presence**, open it and choose **Download**.
4. Restart Home Assistant.

### By hand

Copy `custom_components/smarttag_presence` into Home Assistant's `/config/custom_components/`, then
restart Home Assistant.

It needs Bluetooth working in Home Assistant: a local adapter or ESPHome Bluetooth proxies. The
tests pass on Home Assistant 2026.10.4 and 2026.11.3.

## Add a tag

Go to **Settings > Devices & services > Add integration > SmartTag Presence** and choose one of
these:

- **Paste the tag's Raw JSON.**
  - Open https://my.smartthings.com/advanced, then **Devices**, pick the tag, and choose
    **Raw JSON**.
  - Copy all of it and paste it into the box.
  - Repeat for each tag. If you paste JSON that holds several tags, you can choose which ones to
    add.
- **Type the values in.** Copy `bleD2D.encryptionKey`, `bleD2D.metadata.privacyIdSeed` and
  `bleD2D.metadata.privacyIdInitialVector` from the Raw JSON.

Each tag becomes its own device. **Configure** changes the away time. **Reconfigure** takes a new
Raw JSON if a tag is reset and added to SmartThings again (its keys change).

The keys let anyone track the tag. Home Assistant stores them in its config entries, and they are
removed from diagnostics downloads. Keep backups private.

## Notes

- A tag broadcasts every few seconds in every state. The integration reacts as soon as Home
  Assistant passes an advert on. It also re-checks every 30 seconds, because Home Assistant only
  passes on adverts that changed.
- After a restart, presence keeps its previous state for up to 2 minutes while the scanners report
  in, so it doesn't flash "away".
- The meaning of tag states 4 and 5 differs between sources. This integration follows Yu et al.
  (4 = paired, 5 = connected to one device).

## Use it responsibly

Only add tags you own. Anyone who has a tag's keys can follow that tag, so don't share them. This
project isn't affiliated with or endorsed by Samsung. The advert format comes from published
research and could change with a firmware update.

## Credits

- Tingfeng Yu, James Henderson, Alwen Tiu and Thomas Haines, *Privacy Analysis of Samsung's
  Crowd-Sourced Bluetooth Location Tracking System*, USENIX Security 2024.
- Kieron Quinn's [uTag](https://github.com/KieronQuinn/uTag) wiki, for the service-data layout and
  the privacy ID pool.

## Tests

```bash
uv venv -p 3.14 .venv && VIRTUAL_ENV=.venv uv pip install -r requirements_test.txt
.venv/bin/python -m pytest
```

The test harness on PyPI targets 2026.10. To run the suite on 2026.11, install
`homeassistant==2026.11.3` with `--no-deps` plus its core and Bluetooth requirements, and
`import homeassistant` before pytest starts. HA 2026.11 has to alias httpx first.

The key derivation is checked against known-answer values computed separately with `openssl`.
The config flow and entities are tested in Home Assistant's test harness, with adverts fed through
its Bluetooth manager.
