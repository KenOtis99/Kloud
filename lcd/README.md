# Kloud LCD

A 16x2 character screen (GWT-C1627A-RGB V1.1) that cycles through the last sync, any errors and the free storage, five
seconds each. Readings come from the [dashboard](../dashboard), so install that first.

The text is turned 180 degrees because the screen is mounted upside down. For a screen the right way up, add `--normal`
to the end of the `ExecStart` line in `kloud-lcd.service`.

## Wiring

![Wiring between the Raspberry Pi header, the breadboard rails and the screen](../docs/lcd-wiring.png)

**Turn the Pi off and unplug it before moving any wire.** Pi numbers are physical pin positions, not GPIO numbers.

| Screen pin | Goes to |
|---|---|
| 1 GND, 5 R/W | Ground (Pi 14) |
| 2 5V, 15 LED+ | 5V (Pi 2) |
| 3 V0 | Middle leg of a 10k contrast knob, with an outer leg to ground |
| 4 RS | Pi 40 (GPIO 21) |
| 6 E | Pi 37 (GPIO 26) |
| 7 to 10 | Not used |
| 11 D4, 12 D5, 13 D6, 14 D7 | Pi 35, 33, 31, 29 (GPIO 19, 13, 6, 5) |
| 16 Red, 17 Green, 18 Blue | Ground. All three make white; leave some out for another colour. |

- **R/W must go to ground.** Otherwise the screen can send 5V signals into the Pi's 3.3V pins.
- This screen has resistors for its backlight on the board. Many others don't and need one added.
- The backlight is wiring only, so the Pi can't change its colour or brightness.

## Install on the Pi

```bash
sudo apt install python3-lgpio raspi-utils-core     # already there on most Pi systems
mkdir -p ~/kloud-lcd ~/.config/systemd/user
cp lcd_hello.py lcd_status.py ~/kloud-lcd/
python3 ~/kloud-lcd/lcd_hello.py                    # checks the wiring, then shows a message
```

If the check finds a problem, it says which pin and sends nothing to the screen. If it says "Sent" but you see only
blocks or nothing, turn the contrast knob. Once the message shows (upside down is fine), start the status pages:

```bash
cp kloud-lcd.service ~/.config/systemd/user/
loginctl enable-linger                              # start at boot, without logging in
systemctl --user daemon-reload
systemctl --user enable --now kloud-lcd
```

Stop the service (`systemctl --user stop kloud-lcd`) before running `lcd_hello.py` again, since both drive the screen.

## Changing the pages

`pages()` in `lcd_status.py` builds the list, and `SECONDS` sets the time for each. The error rules in `errors()` follow
`issues()` in the dashboard's `index.html`, so change both together.

The screen can't rotate text. Letters that look the same upside down use its built-in font, and the rest are drawn as
custom characters, which it can only hold 8 of at a time. That is why pages use capitals and short wording.

`python sim/test_status.py` checks on any computer that every page fits, and draws some of them to `sim/pages.png`. It
needs Pillow (`pip install pillow`).
