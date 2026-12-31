# Private Jack - Home Assistant Custom Integration

A custom Home Assistant integration that communicates with Jackery solar generators over Bluetooth Low Energy (BLE).

[![hacs_badge](https://img.shields.io/badge/HACS-Custom-orange.svg)](https://github.com/custom-components/hacs)

[![version](https://img.shields.io/github/v/tag/porcupin26/private_jack?label=version&color=blue)](https://github.com/porcupin26/private_jack/releases)

Tested with the **Jackery Explorer 240 and Explorer 5000**, but should work with other Jackery portable and box models that use the same BLE protocol.

The **Explorer 5000 Plus** (model code 13) is confirmed working as well.

The **Explorer 1000 v2** (JE-1000D, model code 8) is [reported](https://github.com/porcupin26/private_jack/issues/20) to work with the same RC4 protocol and advertisement-derived key, tested with a separate implementation based on this project.

## Features

- Auto-discovery of Jackery devices via BLE scan
- Automatic encryption key derivation from BLE advertisements for most models; [some newer stations need a key from Jackery](#bluetooth-key-for-newer-models)
- Real-time sensor data (battery, power, temperature, voltage, frequency)
- Switch controls for AC, DC, USB, car output, UPS mode, and super charge
- Select controls for light mode, charge mode, battery save, and energy saving timer
- Automatic time sync on connection
- Auto-reconnect on connection loss with retry logic; short dropouts don't make entities unavailable
- Energy totals (kWh) for Home Assistant's Energy Dashboard
- Diagnostics download for bug reports, without your keys, serial number or address
- Bluetooth signal diagnostic sensor (disabled by default): signal strength at the last connect and the adapter or Bluetooth proxy holding the connection

## Supported Devices

| Model Code | Name | DC | Split DC | AC | UPS | Light | Super Charge |
|---|---|---|---|---|---|---|---|
| 1 | E3000Pro | Y | N | Y | N | Y | N |
| 2 | E2000Plus | Y | N | Y | N | Y | N |
| 4 | E300Plus | Y | N | N | Y | Y | N |
| 5 | E1000Plus | Y | Y | Y | Y | Y | N |
| 6 | E700Plus | Y | Y | N | Y | Y | N |
| 7 | E280Plus | Y | N | Y | Y | Y | N |
| 8 | E1000Pro2 / E1000 v2 | Y | N | Y | Y | Y | Y |
| 9 | E240 | Y | N | N | Y | N | Y |
| 10 | E600Plus | Y | N | Y | Y | Y | Y |
| 12 | E2000Pro2 | Y | N | Y | Y | Y | Y |
| 13 | E5000Plus | Y | Y | Y | N | Y | N |
| 14 | E3000 | Y | N | Y | N | Y | N |
| 15 | E900 | Y | N | Y | Y | Y | Y |
| 16 | E1800 | Y | N | Y | Y | Y | Y |
| 17 | E1500Ultra | N | N | Y | N | Y | N |
| 18 | E1100Pro2 | Y | N | Y | Y | Y | Y |
| 19 | HP3000 | Y | N | Y | N | Y | N |
| 20 | HP3600 / Explorer 3600 Plus ([needs a key](#bluetooth-key-for-newer-models)) | Y | N | Y | N | N | Y |
| 21 | E1500V2 | Y | N | Y | Y | Y | N |
| 22 | HP5000Plus | Y | Y | Y | N | Y | N |
| 27 | E2000Plus (newer version, [needs a key](#bluetooth-key-for-newer-models)) | Y | N | Y (2 outputs) | Y | ? | Y |

**Model names** can differ between Jackery app versions and regions. For example, model code 8 also appears as "E1000" and is used by the Explorer 1000 v2.

**Encryption:** Models 20 (HP3600) and 21 (E1500V2) use AES-128-CBC. Model 20, and possibly 21, needs a [key issued by Jackery](#bluetooth-key-for-newer-models). The other portable models in the table use RC4. Box/stationary devices use AES-128-CBC. For model codes not in the table, the integration tries RC4 and then AES. Model 27, and possibly other newer models or firmware, use AES with a key issued by Jackery instead.

**Split DC models** (5, 6, 13, 22) expose separate USB and car DC outputs instead of a single DC switch.

## Prerequisites

- Home Assistant instance with Bluetooth adapter available
- Jackery device powered on and within Bluetooth range
- The Jackery device should NOT be connected to the official Jackery app at the same time (only one BLE connection is possible)

## Installation

### Manual Installation

1. Copy the `custom_components/private_jack` folder into your Home Assistant `config/custom_components/` directory:

```
config/
  custom_components/
    private_jack/
      __init__.py
      config_flow.py
      const.py
      coordinator.py
      manifest.json
      select.py
      sensor.py
      switch.py
      strings.json
      translations/
        en.json
      lib/
        __init__.py
        ble_client.py
        commands.py
        crc.py
        crypto.py
        key_derivation.py
        parser.py
```

2. Restart Home Assistant

## Configuration

1. Go to **Settings > Devices & Services**
2. Click **Add Integration**
3. Search for **Private Jack**
4. The integration will scan for nearby Jackery devices (this takes about 10 seconds)
5. Select your device from the list
6. The integration will automatically derive the encryption key and set up the device

Most models need no manual configuration of addresses or encryption keys.

### Bluetooth key for newer models

Some newer stations only accept a key that Jackery's cloud issues for each unit. Private Jack can't work this key out, so you have to fetch it once and paste it in.

**Which stations need it**

"v2" in the name doesn't tell you whether a station needs a key:

| Station | Needs a key? |
|---|---|
| Explorer 2000 Plus, newer version (model code 27) | Yes, confirmed on a real station |
| Explorer 1000 v2 (model code 8) | No, [reported](https://github.com/porcupin26/private_jack/issues/20) to work without one |
| Explorer 1500 v2 (model code 21) | Unconfirmed, see [#12](https://github.com/porcupin26/private_jack/issues/12) |
| Explorer 3600 Plus / HP3600 (model code 20) | Yes, [reported](https://github.com/porcupin26/private_jack/issues/21) on one station |
| Explorer 2000 v2 and 3000 v2 | Unconfirmed, see [#11](https://github.com/porcupin26/private_jack/issues/11) |

**Why it's needed**

Older stations use a key that can be worked out from what they broadcast over Bluetooth, so Private Jack does that for you. The newer ones use a separate key for each unit, which Jackery's cloud gives to the app after you log in. We haven't found a way to work it out from the broadcast or the serial number. Jackery hasn't told us why it changed this, but one effect is that being nearby is no longer enough to control the station.

**What to know before you fetch it**

- Fetching the key needs internet access and your Jackery login. After that, Private Jack talks to the station only over Bluetooth.
- Private Jack never contacts Jackery and never asks for your Jackery password. It stores only the key, in your Home Assistant configuration, so your backups contain it too.
- The tool below is a separate, unofficial project, and it sends your login to Jackery's servers. Neither project is affiliated with Jackery, and Jackery could change or block this at any time.
- Each key works for one station only.

**How to get it**

One way to get it is [jackerymon](https://github.com/charlieh0tel/jackerymon), a separate project for Linux:

1. Add the station to your account in the Jackery app.
2. Run `jackerymon key` near the station. It asks for your Jackery login. Don't use `--bind`, because that can change which account owns the unit.
3. Copy the `bluetoothKey` value from the file it saves.
4. Paste it when Private Jack asks for it. If the station is already set up, open its menu under **Settings > Devices & Services > Private Jack** and choose **Reconfigure**.

Keep the key private: anyone nearby who has it can control your station.

If one of the unconfirmed stations above connects but its replies can't be decrypted, its key may be worth trying. Please report the result in the linked issue, without posting the key.

## Entities

Only the entities your station reports a value for are added. If one shows as no longer provided after an update, your station never reported it and you can delete it.

### Sensors

| Entity | Description | Unit |
|--------|-------------|------|
| Battery Level | Current battery percentage | % |
| Battery Temperature | Battery temperature | °C |
| Total Input Power | Total charging power | W |
| Total Output Power | Total discharge power | W |
| AC Input Power | AC wall charger input | W |
| AC Output Power | AC inverter output | W |
| DC/Solar Input Power | Solar panel / DC input | W |
| AC Output Voltage | AC output voltage | V |
| AC Output Frequency | AC output frequency | Hz |
| Input Energy | Total energy taken in, from all inputs | kWh |
| Output Energy | Total energy delivered | kWh |
| Solar Energy | Total energy from solar and other DC inputs | kWh |
| Energy Saving Timer | Idle output timer setting | min |
| Error Code | Device error code (0 = no error) | - |

**Energy totals** are calculated from the power readings every 30 seconds, so they are estimates. They start at zero, continue after a restart, and leave out gaps of more than 5 minutes. In the Energy Dashboard, use Input Energy and Output Energy for the battery, and Solar Energy for solar production.

### Switches

| Entity | Description |
|--------|-------------|
| AC Output | Turn the AC inverter on/off |
| AC Output 1 / 2 | Turn each AC output on/off, on stations that control them separately |
| DC Output | Turn the DC output on/off (single DC models) |
| USB Output | Turn the USB ports on/off (split DC models) |
| Car Output | Turn the car DC output on/off (split DC models) |
| UPS Mode | Enable/disable UPS (uninterruptible power supply) mode |
| Super Charge | Enable/disable super fast charging |

### Selects

| Entity | Options | Description |
|--------|---------|-------------|
| Light Mode | off, low, high, sos | Control the built-in light |
| Charge Mode | fast, silent, custom | Set the charging mode |
| Battery Save | full, save, custom | Battery usage mode (full 0-100%, save 15-85%, custom) |
| Energy Saving | Never, 2h, 8h, 12h, 24h | Turn off idle outputs |
| Auto power-off | Never, 2h, 8h, 12h, 24h | Turn off the station after inactivity. Only shown if the station reports this timer. |

## Polling Interval

The integration polls the device every **30 seconds** by default. Each poll establishes or reuses a BLE connection, sends a status query, and collects the response.

If a poll fails, entities keep their last values. They become unavailable after 5 failed polls in a row, which takes at least 2 minutes.

## Troubleshooting

### Device not found during scan

- Make sure the Jackery device is powered on
- Make sure Bluetooth is enabled on your Home Assistant host
- Move the HA host closer to the Jackery device (BLE range is typically 10-15 meters)
- Make sure the official Jackery app is not connected to the device (only one BLE connection at a time)
- The Jackery app can keep the BLE connection even when it is set to use Wi-Fi. The unit stops advertising while anything is connected, so turn off Bluetooth on the phone (or force-quit the app) and check that the unit's Bluetooth icon is blinking
- On Explorer Plus models, Wi-Fi and Bluetooth switch off automatically if no device connects within 2 hours of power-on (the Bluetooth icon goes dark). Hold the **USB** and **AC** buttons together until the Wi-Fi and Bluetooth icons light up to turn them back on
- To clear a stored Wi-Fi network and the app binding, hold **POWER** and **USB** together for about 5 seconds. The unit reboots (AC outputs may briefly drop) and the app account is unbound

### Station listed without a serial number

If the list shows only `HT (address)` without `SN:`, Home Assistant hasn't received the station's serial number and model, so setup may not work. Restart the whole Home Assistant system, not just Home Assistant itself, then add the station again. If it was already added this way, remove it first.

### Connection drops or timeouts

- The integration retries on subsequent polls. If it stays disconnected, check whether any adapter or proxy has seen a fresh advertisement from the station since the drop.
- Check Home Assistant logs for error messages: **Settings > System > Logs**, filter for `private_jack`

### Connected, but notification characteristic `ee02` was not found

This is different from a scan failure: Home Assistant connected to the station, but could not subscribe to status updates. Check which adapter made the connection in **Settings > Devices & services > Bluetooth**.

On a local Linux adapter, distinguish a Bluetooth connection from successful service discovery. If the link closes before `bluetoothctl info <address>` shows `ServicesResolved: yes`, even with Private Jack disabled, discovery is also failing outside the integration. Check the host's Bluetooth logs. In one [Explorer 5000 Plus report](https://github.com/porcupin26/private_jack/pull/16#issuecomment-7657823470), removing the device did not restore discovery; rebooting the HA host did.

If discovery completes but `ee02` is still missing, BlueZ may be using an old list of services. See [Bleak's Linux troubleshooting guide](https://bleak.readthedocs.io/en/stable/troubleshooting.html#id4) before removing a device: removal disconnects it and can discard a pairing. This is a host-adapter step; it does not clear an ESPHome proxy's state.

### Switches not working

- The device must be connected and responding to status queries before control commands will work
- Some commands may not be supported by all models (e.g. UPS mode is not available on all devices)
- Check logs for "Failed to send command" errors

### Downloading diagnostics

Open **Settings > Devices & Services > Private Jack**, open the station's menu and choose **Download diagnostics**. The file shows the model, encryption type, last error and the numbers the station reports. Keys, the serial number, the address and any text values are removed, but look through it before you share it.

### Viewing debug logs

Add the following to your `configuration.yaml` to enable debug logging:

```yaml
logger:
  logs:
    custom_components.private_jack: debug
```

Restart Home Assistant after changing the log level.

## How It Works

1. **Discovery**: Scans for BLE devices with known Jackery name prefixes (HT, JACKERY, JK, EXPLORER)
2. **Key Derivation**: Extracts the device serial number from manufacturer data, decrypts the service data using RC4, and derives an encryption key from the serial number suffix, device GUID, and a static salt. Some newer models use a [key issued by Jackery](#bluetooth-key-for-newer-models) instead
3. **Connection**: Connects via BLE GATT with retry logic, subscribes to notification characteristic for responses
4. **Encryption**: Commands are encrypted (RC4 or AES depending on model) before sending; responses are decrypted and validated via CRC-16
5. **Polling**: A `DataUpdateCoordinator` queries device properties every 30 seconds and updates all sensor/switch/select entities
6. **Disconnect**: Follows the Android app disconnect sequence (stop notifications, disconnect GATT, short delay)

## Dependencies

These are installed automatically by Home Assistant:

- `bleak` >= 0.21.0 (BLE communication)
- `pycryptodome` >= 3.19.0 (AES encryption)

## License

This integration is provided as-is for personal use. It is based on reverse engineering of the Jackery BLE protocol and is not affiliated with or endorsed by Jackery Inc.
