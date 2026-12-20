# Completing PixelCut

PixelCut is the director. Stash-viewer is the shelf that plays a file. The `.kdenlive` project is the cut both of them meet on. This plan finishes that director, puts a 1950s house around the choices you already make, and seats one critic in the lobby before the premiere.

The plan is the work. It does not build the house.

## What "done" means

A person can take a reel from the shelf, lay a beginning, a middle, and an end on the PixelCut timeline, sit in the house and watch it, read one critic's card, accept or refuse each line, and premiere the cut they kept. One undo removes the last accepted note. The project file the house plays is the same file the MCP writes.

These are in, and they stay:

- `director_assemble` lays three acts from one file and saves a `.kdenlive` project. The plan is one undo.
- A quiet span after a line can be held, and it stops before the next act.
- `director_screen` marks each span with a guide and records length, brightness, and sharpness. A dark, soft, or very short span is flagged. The note does not decide whether the cut stays.
- Tests in `mcp/tests/test_director.py` cover the plan, the pause hold, the saved project, the render, and the two undos.

These are not in, and "done" includes them:

- The Mac window opens that project (`packaging/macos/build_macos_arm64.sh` has not been run as part of this work).
- The brief (tone, length, whose words, music off the line) is stored on the project, not only in the tool arguments.
- Parakeet V3 word times, InsightFace turns, Runway, ElevenLabs, and Time Travel are not wired. They stay crew. They are not required for the first premiere.
- There is no house, and there is no critic.

## The house is a mode, not a new app

Kdenlive's project monitor is already the screen (`src/monitor/view/ProjectMonitor.qml`). The house is a mode of that monitor. The timeline, the bins, and the effects stay where they are. The theatre is built out of the choices, so a control that does not correspond to a real editorial act does not get a button.

| Choice | What it does | What it looks like |
|---|---|---|
| Take your seat | Plays the locked cut from the zone in-point | The monitor fills. The chrome dims to velvet. `Countdown.qml` is the house lights going down. |
| The program | Shows the brief and the act guides | A card: title, tone, length, beginning, middle, end. Not a dashboard. |
| Hold this pause | Extends the quiet span after the line, up to the length you set | An usher's note on that guide. The timeline updates. One undo. |
| Drop this beat | Lifts that span off the timeline | The seat goes empty. The surrounding acts close up. One undo. |
| The critic's card | Asks for the lobby note, then waits | A card on the seat. Nothing on the timeline changes until a line is accepted. |
| Premiere | Renders the locked timeline | The curtain opens on the file. No further crew runs inside this action. |

Visual language stays inside that mode: a dark house, a warm bulb on the card, a curtain that parts when playback starts. The editing UI does not get restyled. `Countdown.qml` is reused for the lights. A new `House.qml` beside `ProjectMonitor.qml` is the only new view.

The program face is a serif on the card only. Timecodes stay the figures they already are.

## The critic sits in the lobby

Yes. One critic. It polishes nothing by itself.

`director_screen` can say a frame is dark, soft, or very short. It cannot say the pause ate the joke, the fade covered the button, or the middle is longer than the story. That is the critic's only job: read the guides, the measured notes, the words if a transcript is on the project, and the frames at each act's midpoint, then write a card of at most three lines. Each line is one of: hold, trim, or in the way. Each line names a guide.

The card is a suggestion. Accepting a line runs the same `timeline_execute_plan` the director already uses, as one undo. Refusing a line leaves the timeline alone. A second card is allowed only after you have answered the first. The critic never calls Runway, never re-ages a face, and never writes new dialogue.

The model is Qwen VL, already in the registry as `store_llm_qwen_qwen3_vl_8b_instruct` (the 4B and 2B are the copies that fit a 12 GB card). It looks at the frames the screen already grabs. A text pass over the notes is enough when no frame is attached. This is a prompt with a fixed shape, not a new trained judge. If the registry model is not loaded, the house still plays and the card says the critic is out.

Why have it: the measurements will premiere a dark, intact, boring cut. Why not let it recut: that takes the chair PixelCut is sitting in.

## Order of work

1. **The window.** Build the Mac app and open a project `director_assemble` saved. The proof is the same timeline on screen that the tests already render headless.
2. **The brief on the project.** Store tone, target length, and the rules (their words, music off the line, pauses held only when marked) in the `.kdenlive` document properties. `director_assemble` reads them.
3. **The house.** `House.qml` on the project monitor: seat, program, hold, drop, premiere. Hold and drop call the existing timeline operations. Premiere calls the existing render.
4. **The card.** `director_critic` writes the three lines from `director_screen` notes plus the midpoint frames. The house shows the card. Accept runs one plan. The tests use a fixed note fixture so they do not call a live model.
5. **The crew, after a premiere exists without them.** Parakeet word times replace the optional Whisper inside `media_analyze_footage`. InsightFace writes a turn guide the way silences already become holds. Runway Aleph, ElevenLabs, and Time Travel each replace one span and return. They do not open the house.

## What this plan leaves out

A second editor. A theatre skin on the bins and the effects stack. An automatic recut. A score under the joke. A face getting older inside the premiere button. Those stay later, and they stay span jobs.

## How we know the plan was followed

- A `.kdenlive` file from `director_assemble` opens in the Mac window and shows the same three acts.
- House mode plays that cut with the lights down, and the program card matches the brief stored on the project.
- Hold and drop each change one span, and one undo restores it.
- The critic card has at most three lines. Accepting one changes the timeline. Refusing one does not.
- Premiere writes a file. The tests that do not need the Mac app still pass in `mcp/tests/test_director.py`.
