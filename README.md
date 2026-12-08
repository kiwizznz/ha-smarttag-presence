# SmartTag Presence

[![Validate](https://github.com/kiwizznz/ha-smarttag-presence/actions/workflows/validate.yml/badge.svg)](https://github.com/kiwizznz/ha-smarttag-presence/actions/workflows/validate.yml)
[![HACS Custom](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://hacs.xyz/docs/faq/custom_repositories/)

A Home Assistant custom integration that recognises your own Samsung Galaxy SmartTags through Home
Assistant's Bluetooth adapters and ESPHome Bluetooth proxies. It never contacts SmartThings or any
other cloud service: you copy each tag's keys in once, and everything after that is local.

> **Early release.** Tested with the **SmartTag2** (five tags, with ESPHome Bluetooth proxies and
> the Home Assistant host's own adapters), on Home Assistant 2026.10 and 2026.11. The original
> SmartTag and the SmartTag+ use the same broadcast format according to the research below, but
> haven't been tested yet. Reports in the issues, whether it works or not, are very welcome.

A SmartTag changes its Bluetooth address and broadcast ID every 15 minutes, so no stock
integration can follow it. However, the tag's SmartThings record contains the keys it uses to sign
its broadcasts. This integration checks each broadcast's signature with those keys, so it can pick
out your tag among everyone else's.

Method: Yu et al., *Privacy Analysis of Samsung's Crowd-Sourced Bluetooth Location Tracking System*,
USENIX Security 2024, §3.1 and §3.3, and the uTag wiki
(https://github.com/KieronQuinn/uTag/wiki/BLE-Privacy-ID).

## What each tag gets

| Entity | What it shows |
| --- | --- |
| `binary_sensor.<tag>` (presence) | `on` as soon as any scanner hears the tag. `off` once it hasn't been heard for the away time (default 10 minutes). |
| `sensor.<tag>_battery_level` | `very_low`, `low`, `medium` or `full`. The tag broadcasts only these four levels, not a percentage. |
| `binary_sensor.<tag>_battery` | `on` when the battery level is low or very low. |
| `sensor.<tag>_heard_by` | The area of the scanner Home Assistant assigns the tag to (for example "Garage"), or the scanner's name if it has no area. See "How Heard by works". |
| `sensor.<tag>_tag_state` | Whether the tag is connected to a device (one or two) or separated from its owner (just separated, separated, or separated for over a day). The `raw_state` attribute has the number the tag broadcast. |
| `sensor.<tag>_last_seen` | When the tag was last heard. It moves on at most every 5 minutes while the tag is present and is exact once it's away. Disabled by default. |
| `sensor.<tag>_signal_strength` | RSSI in dBm. Disabled by default because it changes constantly. |

The broadcast doesn't contain a battery percentage, button presses, a location or motion. Button
presses only reach a phone over a connection to the tag, which this integration doesn't make.

## What you can use it for

- **Is the car home?** Put a tag in the car; its presence turns off about 10 minutes after you
  drive away. Combine it with a charger's "plugged in" state for an instant "home".
- **Left something behind?** Get a reminder when you've left home but the tag on your keys or bag
  is still heard there.
- **Which room is it in?** With Bluetooth proxies around the house, **Heard by** gives the room of
  a bag, a bike or a pet's collar.
- **Battery reminders.** Each tag reports a low battery, so you can replace CR2032s before a tag
  goes quiet.

## When does a tag count as away?

When it hasn't been heard for the **away time**, which is 10 minutes by default. Change it per tag
under **Configure**, anywhere from 1 minute to 2 hours. The integration re-checks every 30
seconds, so in practice presence turns off between 10 and 11 minutes after the tag leaves. It
turns back on as soon as any scanner hears the tag again.

## How Heard by works

Every scanner that hears a tag reports it to Home Assistant. Home Assistant's Bluetooth manager then
gives each broadcasting address one owning scanner, and **Heard by** shows the area of that
scanner's device.

The choice is sticky, so a tag sitting still doesn't flip between rooms. Home Assistant smooths
the signal strength, and a different scanner only takes over when it is at least 16 dB stronger
(22 dB if it just lost the tag), or when the current scanner stops hearing it. A tag changes its
address about every 15 minutes, which starts the choice over. A new room only shows once it has
held for two checks in a row (30 seconds), so a brief hand-over doesn't flicker.

- It gives a room, not a position. A tag in a room with no scanner shows the nearest room that has
  one.
- A tag about the same distance from two scanners can report either room.
- Give every scanner an area in Home Assistant, including the host's own Bluetooth adapters, so it
  reads as a room name.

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

## Find your tag's keys

Each tag needs three values that SmartThings keeps for it. You copy them once per tag, and nothing
else is ever read from SmartThings.

1. Open **[SmartThings Advanced](https://my.smartthings.com/advanced)** and sign in with the Samsung
   account your tags belong to.
2. Choose **Devices** in the menu. Your tags are listed under the names you gave them in the
   SmartThings app.
3. Click a tag's name. On its page, **Type** shows `BLE_D2D` and **Model** shows something like
   `IM-SmartTag2-BLE-UWB`. That confirms it's a tag.
4. Find the **Raw JSON** box and choose **View**.
5. Click inside the JSON, select all of it (Ctrl+A, or Cmd+A on a Mac) and copy it. Any text
   around the JSON, such as the window title, is ignored when you paste.

If you would rather type the values in, these are the fields to copy from that JSON:

| Field in Home Assistant | Where it is in the Raw JSON | What it looks like |
| --- | --- | --- |
| Encryption key | `bleD2D` > `encryptionKey` | 44 characters, ending in `=` |
| Privacy ID seed | `bleD2D` > `metadata` > `privacyIdSeed` | 12 characters, usually starting `AAAAAA` |
| Privacy ID initial vector | `bleD2D` > `metadata` > `privacyIdInitialVector` | 24 characters, ending in `==` |
| Privacy ID pool size | `bleD2D` > `metadata` > `privacyIdPoolSize` | a number, usually `2000` |

The relevant part of the JSON looks like this (values shortened):

```json
"bleD2D": {
  "encryptionKey": "Xy3…Qk=",
  "metadata": {
    "privacyIdSeed": "AAAAAABx…=",
    "privacyIdInitialVector": "Pq7…Zw==",
    "privacyIdPoolSize": 2000
  }
}
```

**Treat these values like a password.** Anyone who has them can follow that tag. Don't post a Raw
JSON in an issue or forum thread, because it also contains your account and location IDs. Home
Assistant stores the keys in its config entries and removes them from diagnostics downloads, so keep
your backups private.

## Add a tag

Go to **Settings > Devices & services > Add integration > SmartTag Presence** and choose one of
these:

- **Paste the tag's Raw JSON** that you copied above.
- **Type the values in**, using the table above.

Repeat for each tag. Each one becomes its own device. If you paste JSON that holds several tags,
you can choose which ones to add.

**Configure** changes how long a tag must go unheard before it counts as away. **Reconfigure**
takes a fresh Raw JSON if a tag is reset or added to SmartThings again, because its keys change.

## Automation examples

Replace the entity IDs with your own: they come from each tag's name and appear on its device page.

Notify when the car leaves home:

```yaml
automation:
  - alias: "Car left home"
    triggers:
      - trigger: state
        entity_id: binary_sensor.car
        from: "on"
        to: "off"
    actions:
      - action: notify.notify
        data:
          message: "The car has left home."
```

Remind you if you've gone out without your keys. This waits longer than the keys' away time, so
it doesn't fire while the tag is still counting down after you leave with it:

```yaml
  - alias: "Keys left at home"
    triggers:
      - trigger: state
        entity_id: person.you
        to: "not_home"
        for: "00:12:00"
    conditions:
      - condition: state
        entity_id: binary_sensor.keys
        state: "on"
    actions:
      - action: notify.mobile_app_your_phone
        data:
          message: "Your keys are still at home."
```

Warn when any tag's battery is low:

```yaml
  - alias: "SmartTag battery low"
    triggers:
      - trigger: state
        entity_id:
          - binary_sensor.car_battery
          - binary_sensor.keys_battery
        to: "on"
    actions:
      - action: persistent_notification.create
        data:
          message: "{{ trigger.to_state.name }} is low. Time for a new CR2032."
```

## Notes

- A tag broadcasts every few seconds in every state. The integration reacts as soon as Home
  Assistant passes an advert on. It also re-checks every 30 seconds, because Home Assistant only
  passes on adverts that changed.
- After a restart, presence keeps its previous state for up to 2 minutes while the scanners report
  in, so it doesn't flash "away".
- A new battery restarts a tag's clock from zero, so it reads as July 2020. Until your phone sets
  the clock again, the tag's broadcasts are ignored, because without real time to check against, a
  recording could be replayed. With the phone nearby this took under 8 minutes in testing. Home
  Assistant's log says when this is happening, and diagnostics count the ignored broadcasts.
- Tag states 4 and 5 both mean "connected to one device", and both show as **Connected**. Sources
  differ on what separates them. Tags held connected by their owner's own phone have been seen
  reporting either one (thanks to [issue #1](https://github.com/kiwizznz/ha-smarttag-presence/issues/1) for the first
  report), so `raw_state` keeps the number
  for anyone who wants to look further.

## Troubleshooting

- **A tag never shows as present.**
  - Check that Bluetooth works in Home Assistant (Settings > Devices & services > Bluetooth), and
    that your ESPHome proxies are online and in range of the tag.
  - Check that you pasted the Raw JSON of the right tag.
  - If you've just changed its battery, keep your phone near the tag for a few minutes so it can
    reset the tag's clock.
  - Look in the Home Assistant log for a SmartTag Presence warning about the tag's clock. One that
    says the clock is hours from now usually means Home Assistant's own clock is wrong.
- **Heard by shows a scanner's name instead of a room.** Give that scanner's device an area:
  Settings > Devices, then the ESPHome proxy or the host's Bluetooth adapter.
- **Heard by shows the wrong room.** Home Assistant keeps a tag with the scanner that has it until
  another is clearly stronger (see "How Heard by works"). A room without a scanner shows the
  nearest room that has one, so adding a proxy there helps.
- **Presence turns off while the tag is home.** The tag is at the edge of your scanners' range.
  Add a proxy nearer to it, or raise the away time under Configure.
- **"The stored keys for this tag can't be decoded".** Use Reconfigure and paste the tag's Raw
  JSON again.
- **Reporting a problem.** Download the tag's diagnostics from its device page; the keys are
  removed from it. For more detail, turn on debug logging:

  ```yaml
  logger:
    logs:
      custom_components.smarttag_presence: debug
  ```

## Remove it

1. Go to Settings > Devices & services > SmartTag Presence. For each tag, open its **⋮** menu and
   choose **Delete**. This removes the tag's device, its entities and its stored keys.
2. In HACS, open **SmartTag Presence**, then **⋮** > **Remove**, and restart Home Assistant. If
   you installed it by hand, delete `custom_components/smarttag_presence` instead.

## Use it responsibly

- Only add tags you own. Anyone who has a tag's keys can follow that tag, so don't share them.
- Bluetooth presence can be faked by someone nearby relaying your tag's live broadcast. Each
  broadcast must carry the tag's signature and a clock within 2 hours of now, so a recording
  played back later is rejected. Even so, don't use this sensor to unlock doors or disarm alarms.
- This project isn't affiliated with or endorsed by Samsung. The broadcast format comes from
  published research and could change with a firmware update.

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

The code passes `mypy --strict`. The key derivation is checked against known-answer values
computed separately with `openssl`.
The config flow and entities are tested in Home Assistant's test harness, with adverts fed through
its Bluetooth manager.
