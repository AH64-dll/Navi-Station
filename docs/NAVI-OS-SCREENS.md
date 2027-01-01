# Screens for agents in Navi OS

Agents started from a project can see and use web pages and programs with windows through the tool `navi_os_computer`. Everything happens in Navi OS. Your own mouse, keyboard and windows are never used.

Each agent gets its own screen by giving it a name. A screen has its own mouse, keyboard focus, browser profile and message bus, so several agents or subagents can work at the same time. Screens belong to one project.

## How an agent uses it

1. `{"open": "https://example.com"}`, or a command that starts a program. The reply has an image, numbered rows for the controls, and a view number.
2. `{"view": 4, "actions": [{"set": {"name": "Email", "value": "a@b.c"}}, {"click": {"name": "Save"}}]}`. All steps that are already known go in one request. The reply shows the result.
3. `{"close": true}` when done. Unused screens close after 30 minutes, with their programs and browser logins.

Steps based on an old view are refused, so an agent cannot click where something used to be.

## See it yourself

Press **Navi OS** in the Navi window, next to Sessions, or run `navid vm os watch`. A page opens in your browser with the Navi OS desktop and the screen of every agent. It turns Navi OS on if needed.

- Pictures change once per second. Press one to make it larger. Pages in the light browser show what their agent saw last.
- The page can only look. It does not click, type, slow an agent down or keep an unused screen open.
- It works only on this PC, at an address with a random key. Agents cannot ask for it. It ends 3 minutes after you close it.

## Two browsers

Web addresses open in [Blood Browser](https://github.com/context-dot-dev/blood-browser) 0.1.14. It draws no window and needs much less memory. An agent gets Chrome on its screen with `{"open": "https://...", "browser": "chrome"}`. Replies say when Chrome is needed:

- Passwords. Blood Browser's agent tools refuse them, and its encryption code has not been audited.
- Audio and video. It has no decoder.
- `file://` addresses, which change to Chrome without asking. Clicks on a point in the image.
- Confirm dialogs, which it answers with cancel.
- Pages that fail. When a page does not answer for 15 seconds, Navi opens it in Chrome by itself and uses Chrome for that site from then on. Reddit needs this, because one of its scripts never ends in Blood Browser.
- Checking how the project's own page looks for its users.

Stack Overflow, Booking.com and YouTube first send an almost empty page. Navi waits up to 8 seconds for the rest. Blood Browser 0.1.14 loses the next page when a page uses its cookies while it is left, as GitHub, react.dev and YouTube do. Navi prevents this, so links on such pages work. Blood's developers have fixed it in their source, and their next version will not need this.

| Same page | Blood Browser | Chrome on a screen |
|---|---|---|
| github.com/trycua/cua | 236 MB | 602 MB |
| react.dev | 91 MB | 500 MB |
| Wikipedia, Cairo | 150 MB | 627 MB |
| Fill in and send a small form | 0.6 s | 1.8 s |

Nine agents with a small page each needed 165 MB together, and eight of them opened and sent a form at the same time in 1.2 s.

The disk also has Blood Browser 0.1.3 for offline jobs. It stays, because those jobs compare their images with a known checksum.

## How it works

- [`computer.py`](../crates/navi-vm/python/computer.py) on the PC checks each request and adds it to the history. Typed text stays out of the history.
- [`guest_desktop.py`](../crates/navi-vm/python/guest_desktop.py) runs in Navi OS and makes the screens. The PC sends it when it is first needed, so the disk does not have to be rebuilt.
- [`watch.py`](../crates/navi-vm/python/watch.py) is the page that shows the screens to the owner.
- [cua-driver](https://github.com/trycua/cua) 0.91.1 (MIT) reads windows and sends input. Navi OS downloads it from GitHub once, 15 MB, and checks its SHA-256. Blood Browser (MIT) is downloaded the same way, 14 MB. This needs the internet once, unless the disk has them in `/opt/navi/cua-driver/0.91.1/` and `/opt/navi/blood-browser/0.1.14/`. Telemetry and updates are off.

## Why this combination

Measured on January 1, 2027 in Navi OS 0.1.1 with 4 processors and no graphics card, on a Fedora PC.

| | T3 OS desktop tool | cua-driver alone | Navi screens |
|---|---|---|---|
| Reaches agents on the PC | No, only agents inside Navi OS | No | Yes |
| Knows the controls in a window | No, only pixels | Yes | Yes |
| Steps in one request | 1 | 12 | 12 |
| Several agents | One screen per session, shared by its subagents | One shared screen. Typing into Chrome in the background is refused | One screen per agent |
| Image of a page | 213 KB PNG | 12 to 85 KB JPEG | 12 to 85 KB JPEG |

- A screen needs about 30 MB and its driver about 32 MB. The driver closes after 5 unused minutes. Chrome needs about 270 MB more on each screen.
- Looking at a screen takes 0.15 to 0.2 s from the agent's side. Filling in and sending a form with four fields takes 1.6 s.

`computer-use-linux` and `open-computer-use` were only compared by their documentation. Both work on one shared desktop.

## Limits

- At most 12 screens and 24 light browsers. New ones are refused when less than 600 MB of memory is free.
- Programs that do not describe their windows, such as games and canvas apps, can only be used through points in the image.
- cua-driver 0.91.1 clears a web dropdown when it is asked for the option that is already chosen. Navi leaves out such steps and shows the chosen option in the row. If an earlier step in the same request may have changed the dropdown, Navi stops there and the agent sends the rest after looking.
- The Windows side uses the same code, but has not been run on Windows yet.

## Test

~~~sh
python3 -B crates/navi-vm/tests/linux_machine_live.py screens --navid target/dist/navid --image navi-os-0.1.1.qcow2 --work /folder/with/space
python3 -B crates/navi-vm/tests/linux_machine_live.py pages --navid target/dist/navid --image navi-os-0.1.1.qcow2 --work /folder/with/space
~~~

To update cua-driver or Blood Browser, change the version and checksum in `guest_desktop.py` and `navi-os/upstream.lock`, and run these tests.
