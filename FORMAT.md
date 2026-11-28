# Marrow recording format — `marrow-recording-v1`

One session per file. Plain JSON Lines, UTF-8, one object per line. The first
line is the header; every other line is one event. Events may be out of order in
the file; Marrow sorts by `t` on read.

Nothing in this format is platform-specific. It does not record a device name, a
window size, a browser, an OS, or a pixel coordinate, so a recording made on a Mac
by a collector somebody else wrote is read exactly like one made here. If you
prefer to keep your own capture tool, this is the only contract you need.

## Header (first line)

| key | type | meaning |
|---|---|---|
| `schema` | string | must be `"marrow-recording-v1"` |
| `session_id` | string | your own id for the session |
| `style` | string | one of `mouse_keyboard`, `dictation_pointer`, `touch_onscreen`, or your own label |
| `capture` | string | free text: how it was recorded (`synthetic`, `x11`, `browser`, …) |
| `screen` | string | `fraction` — pointer positions are fractions of the screen, 0..1 |
| `condition` | string | optional: `normal`, `tired`, `late`, … |
| `day` | integer | optional: days since enrollment, for your own bookkeeping |
| `note` | string | optional free text |

`style` is a label the model uses to pick the right feature scales. Two sessions
from the same person in different styles are two different looking recordings;
that is expected and the profile keeps a center per style.

## Events (one object per line)

| `e` | fields | meaning |
|---|---|---|
| `move` | `t`, `x`, `y` | pointer moved to (`x`,`y`), both 0..1 of the screen |
| `down` | `t`, `button` | pointer button pressed (`button` 1 = primary) |
| `up` | `t`, `button` | pointer button released |
| `text` | `t`, `src`, `chars`, `hold_ms` | text arrived |
| `back` | `t` | one correction (backspace), if your collector reports it separately |

`t` is an integer, **milliseconds since the start of the session**, monotonic. It
does not need to be wall-clock time; only differences matter.

For `text`:

- `src` is how the text arrived: `typed` (physical keyboard), `onscreen` (on-screen
  keyboard or tap keyboard), or `inserted` (dictation, paste, autocomplete,
  prediction — anything the person did not key in one character at a time).
  A `src` value of your own is accepted and treated as `inserted` unless it is
  `typed` or `onscreen`.
- `chars` is how many characters arrived in that event. A `typed` event is
  normally 1, but a key-repeat or a swallow of several characters in one event is
  fine.
- `hold_ms` is optional and only meaningful for `typed`: how long the key was
  held down. Omit it if your collector cannot see key-up.
- `backspaces` is optional: how many corrections that event contained.

Corrections matter and are not noise: the pattern of corrections is part of what
distinguishes a person dictating from a person typing, and a mimic who copies
someone's typing speed will not copy their correction rhythm.

## What Marrow needs to reach a decision

A session is judged only if at least 5 of the 14 model features can be computed
from it. In practice: a few hundred pointer samples, or a few dozen keystrokes,
plus some text. A 20-event recording is refused as `undecided` rather than
guessed at — this is deliberate, because a wrong "accept" is the expensive
mistake.

## Minimum viable example

```
{"schema":"marrow-recording-v1","session_id":"demo-1","style":"mouse_keyboard","capture":"x11","screen":"fraction"}
{"t":0,"e":"move","x":0.512,"y":0.334}
{"t":16,"e":"move","x":0.517,"y":0.336}
{"t":33,"e":"down","button":1}
{"t":118,"e":"up","button":1}
{"t":640,"e":"text","src":"typed","chars":1,"hold_ms":71}
{"t":812,"e":"text","src":"typed","chars":1,"hold_ms":66}
{"t":1500,"e":"text","src":"inserted","chars":23}
{"t":2600,"e":"back"}
```

## Writing a collector

Three transactions is all it takes in most environments: emit a `move` at your
input event rate (or sample the pointer at a fixed rate), emit `down`/`up` from
button events, emit `text` from your text-input path and set `src` truthfully.
Divide pointer coordinates by the current screen size to get fractions. If your
platform gives you key-down and key-up separately, subtract them for `hold_ms`.

No capture software is required by this repository, and none is included. The
format exists so that whoever records the sessions can use the tool they already
trust.
