# Kloud LCD

A 16x2 character screen (GWT-C1627A-RGB V1.1) that shows how the server is doing. Readings come from the
[dashboard](../dashboard), so install that first.

![Sample pages as they appear on the screen](../docs/lcd-pages.png)

| When | Screen shows |
|---|---|
| Normally, 5 seconds each | Last sync, errors (one page each), free storage, processor and memory, Pi-hole if it is installed |
| Starting | `STARTING UP`, with what it is waiting for: `STATS`, `HARD DISK` or `PHOTO APP`; then `KLOUD IS READY` |
| Restarting | `RESTARTING` / `BACK SOON` |
| Shutting down | `SHUTTING DOWN` / `WAIT TO UNPLUG` |

- `SHUTTING DOWN` stays on after the Pi is off, because the screen has power until you unplug it. Unplug once the Pi's
  green light stops blinking.
- After a cold start the screen is blank or shows blocks for a while, until the Pi can send to it.
- If something isn't up after 3 minutes, the normal pages take over and show the error.

The Pi-hole page shows `BLOCKED 23%` (last 24 hours) once you have saved an app password, as in
[step 8 of the install guide](../docs/install.md#8-pi-hole-optional). Without one it shows `ADS BLOCKED`. It can also say
`PAUSED`, `RUNNING` (the check was unclear) or `DOWN`.

## Parts

- GWT-C1627A-RGB screen with its 18-pin header soldered on ([spec sheet](https://cdn.hackaday.io/files/1647827050033088/displayspecsheet.pdf))
- Half-size breadboard (30 columns)
- 10k potentiometer (the contrast knob)
- 8 female-to-male jumper wires, Pi to breadboard
- 9 male-to-male jumper wires, on the breadboard

Other 16x2 screens with an HD44780-type controller should work, but check their pin order and whether the backlight needs
a resistor. This one has resistors on the board; many don't.

## Wiring

![Wiring between the Raspberry Pi header, the breadboard rails and the screen](../docs/lcd-wiring.png)

**Turn the Pi off and unplug it before moving any wire.** A 5V wire touching the wrong pin can permanently damage the Pi.

Pi numbers are positions on the header, not GPIO numbers. In the drawing the USB ports are to the right, so pin 1 is at
the lower left. Filled pins are ground.

1. Push the screen's header into the breadboard so each pin has its own column, 1 to 18.
2. Connect the Pi to the breadboard:

| Pi pin | Goes to |
|---|---|
| 2 (5V) | + rail |
| 14 (ground) | − rail |
| 40 (GPIO 21) | Screen 4, RS |
| 37 (GPIO 26) | Screen 6, E |
| 35 (GPIO 19) | Screen 11, D4 |
| 33 (GPIO 13) | Screen 12, D5 |
| 31 (GPIO 6) | Screen 13, D6 |
| 29 (GPIO 5) | Screen 14, D7 |

3. Connect the rest on the breadboard:

| Screen pin | Goes to |
|---|---|
| 1 GND | − rail |
| 2 5V | + rail |
| 3 V0 | Middle leg of the contrast knob; connect one outer leg to the − rail |
| 5 R/W | − rail. **Required:** without it the screen can send 5V into the Pi's 3.3V pins. |
| 7 to 10 | Nothing |
| 15 LED+ | + rail |
| 16 Red, 17 Green, 18 Blue | − rail. All three make white; leave some out for another colour. |

4. Before powering up, check that pin 16 on the Pi is empty (it's next to 14 and easy to hit by mistake), that nothing but
   RS is on 40, and that no wire joins the + and − rails.

The backlight is wiring only, so the Pi can't change its colour or brightness. Don't put a small knob in line with it:
they aren't made for that much current.

## Install on the Pi

From the `Kloud` folder:

```bash
sudo apt install -y python3-lgpio raspi-utils-core  # already there on most Pi systems
mkdir -p ~/kloud-lcd ~/.config/systemd/user
cp lcd/lcd_hello.py lcd/lcd_status.py ~/kloud-lcd/
python3 ~/kloud-lcd/lcd_hello.py
```

This checks the wiring first and sends nothing if it finds a problem.

**Check:** it prints "Sent", and the screen says "Hello kloud!" (upside down is fine at this point). Turn the contrast
knob if you see only blocks or nothing. Then start the real pages:

```bash
cp lcd/kloud-lcd.service ~/.config/systemd/user/
loginctl enable-linger                              # start at boot, without logging in
systemctl --user daemon-reload && systemctl --user enable --now kloud-lcd
```

**Check:** the pages rotate, and `sudo reboot` shows the restart and start-up messages.

If your screen is mounted the right way up, add `--normal` to the end of the `ExecStart` line in `kloud-lcd.service`.
Without it, text is turned 180 degrees for a screen mounted upside down.

## If it doesn't work

Stop the service (`systemctl --user stop kloud-lcd`) before running `lcd_hello.py`, since both drive the screen.

| Problem | Likely cause |
|---|---|
| "no powered screen is detected there" | That data wire is loose or in the wrong column, or the screen has no 5V |
| "should be RS ... holding it low" | The RS wire is on a ground pin, often 39 instead of 40 |
| "should be E ... holding it high" or "pin 16 should be empty" | The − rail isn't on a real ground pin; use 14, not 16 |
| "R/W doesn't look connected to GND" | Screen pin 5 isn't on the − rail |
| "Sent", but blocks or a blank screen | Turn the contrast knob slowly |
| No backlight | Screen 15 isn't on the + rail, or 16 to 18 aren't on the − rail |
| Backlight is only one colour | One or more of screen 16, 17 and 18 aren't on the − rail |
| Garbled text | A loose wire. The screen resets itself on every rotation. |
| `ERROR` / `NO DATA` | The dashboard isn't answering: `systemctl --user status kloud-dashboard` |
| Nothing changes | `journalctl --user -u kloud-lcd -n 20` |

The check can't detect every mistake. In particular, it can't see the backlight wires or a short between the rails.

## Changing the pages

At the top of `lcd_status.py`, `PAGES` chooses which pages show and in what order, and `SECONDS` sets the time for each.
Restart the service afterwards. The rules in `errors()` follow `issues()` in the dashboard's `index.html`, so change both
together.

The screen can't rotate text. Letters that look the same upside down use its built-in font, and the rest are drawn as
custom characters, which it can only hold 8 of at a time. That is why pages use capitals and short wording.

`python lcd/sim/test_status.py` checks on any computer that every page fits, and draws samples to `lcd/sim/pages.png`. It
needs Pillow (`pip install pillow`).
