# Fix an operator-reported bug with an AI agent

An operator reports something the machine does that it shouldn't. It happens once a shift, or only after a jam, and nobody has had the two free hours to chase it. This page walks through the whole loop. Capture the machine's state at the stop, reproduce the bug offline, have an agent write a test and a fix, then review the fix and paste it into CLICK rung by rung.

The agent never touches the PLC or the `.ckp`. It works in the workspace, the same as you do. Every rung it changes comes back through **Review Changes**, where you check it before it goes into CLICK.

These examples use [Claude Code](https://claude.com/claude-code). Any coding agent that runs in a folder and can run commands works the same way.

## The example

The screenshots and the agent's answers on this page come from one real run. The machine is a small conveyor sorter, `ClickConveyor`. A size sensor measures each box, and a diverter pushes the large ones into a separate bin. The operator's report:

> The power blipped while a large box was on the sorter. When it came back, the diverter never fired and the box went straight through. After the power came back, the box was still sitting under the size sensor.

## What you need

- **At the machine:** the PC that runs CLICK Programming Software, and a USB stick. It does not need internet.
- **At your desk:** a computer with internet, [CLICK Programming Software](https://www.automationdirect.com/clickplcs/free-software/free-click-software), [ClickNick](../install.md) and a coding agent.

## 1. Capture the stop at the machine

Do this while the machine is still in the state the operator reported, before anyone resets it.

1. **Read the data.** In CLICK, choose **PLC > Read Data from PLC...**, click **All**, then **Read**. CLICK asks where to save the file. This file holds every tag's value at that moment. Later, the Simulator starts from it.

    ![CLICK's Read Data from PLC dialog with every memory type ticked](../assets/fix-bug-01-read-data.png)

2. **Copy the project.** Copy the `.ckp` that matches the program running in the PLC. If you aren't sure the file on disk matches the PLC, read the project from the PLC first.
3. **Write down what the operator saw.** Use their words. Note what they did, what they expected and what happened, plus the time, the mode and any alarm on the HMI. A few sentences are enough.

Put all three on the stick.

## 2. Open the project at your desk

1. Open the `.ckp` in CLICK Programming Software and save it once.
2. Start ClickNick. It finds the open project and shows the connection at the top of its window.

## 3. Create the permanent workspace

Until you pick a folder, ClickNick uses a temporary workspace inside CLICK's temporary folder. CLICK deletes that folder when it closes, with your tests in it. For this work, make a real one.

1. In the **Workspace** group of ClickNick's main window, open **Options** and choose **View/Setup Workspace...**.
2. The first time, ClickNick asks where to create workspaces. If you choose **One folder for all my PLCs**, ClickNick asks whether to add this PLC to that folder. Choose **Yes**. ClickNick makes the workspace in a folder named for the PLC, such as `Documents\ClickNick\ClickConveyor`.
3. If you choose **Let me choose a folder for each PLC**, click **Choose Folder...** under **Set up this PLC**, and pick an empty folder or make a new one, such as `Documents\ClickConveyor`. When ClickNick asks whether to create the workspace there, choose **Yes**.

If the project has no PLC name yet, ClickNick asks for one. With **One folder for all my PLCs**, the question that offers to add the PLC asks for the name too. When you choose **Yes**, ClickNick writes the name to the project. Save the project in CLICK afterwards to keep the name.

![ClickNick asking for a PLC name and where it will make the workspace](../assets/fix-bug-02-add-plc.png)

The workspace's `.clicknick.toml` holds the CLICK PLC name. The next time you open this project, ClickNick connects the same folder, with every test you wrote last time. You only do this once for each project on this machine.

## 4. Load the stop and save it as a bug

1. In ClickNick, click **Simulate**. In the Simulator, choose **PLC Data... > Browse...** and pick the data file on the stick.
2. ClickNick asks what this state is. Choose **Bug** and give it a short name.
3. Type the operator's report as the note, in their words. Check the date. It comes from the file, so it's usually when you read the data at the machine.
4. Click **Save and copy prompt for AI**.

![The Save machine state dialog with Bug selected, a name, the date from the file and the operator's report](../assets/fix-bug-03-save-state.png)

ClickNick copies the data file into the workspace's `tests/data/` folder, with your note beside it and the kind in both names, and the simulation starts from the machine's state at the stop:

```text
tests/data/2026-12-13-bug-large-box-not-diverted-after-power-cut.csv
tests/data/2026-12-13-bug-large-box-not-diverted-after-power-cut.md
```

The prompt for the agent is now on your clipboard. **Save** does the same without the prompt. Use it for states you want to keep but don't need to hand off yet.

Before you hand it off, look around yourself for a minute. Right-click the output that misbehaved and choose **Why is it ON?** or **Why is it OFF?**, or type `why` and the tag's name in the Console. Sometimes the answer is right there. Here it isn't. The answer says that the diverter is off because the sorter is back in IDLE. The data file holds the state after the sort ended. It does not show what went wrong during the sort. The answer, trimmed:

```text
>>> why DiverterCmd
DiverterCmd = False  [why]
  r13: out(DiverterCmd) -- State(IDLE), IsLarge(False), Manual(False), DiverterBtn(False)
```

## 5. Start the agent and paste the prompt

Open a terminal in the workspace folder and start the agent there.

```text
cd "C:\Users\you\Documents\ClickNick\ClickConveyor"
claude
```

ClickNick has already set this folder up for an agent. `AGENTS.clicknick.md` tells the agent how the workspace works: what it may edit, how to reach the Simulator, and how to propose changes. `.claude/settings.json` lets Claude Code run `clicknick-cli` without asking each time.

Paste the prompt with <kbd>Ctrl</kbd>+<kbd>V</kbd>. It asks for a reproduction and a failing test before any fix:

```text
An operator reported a bug. Their report is in
tests/data/2026-12-13-bug-large-box-not-diverted-after-power-cut.md, and the machine's
state at the stop is the .csv beside it, loaded in the Simulator.

1. Reproduce it in the simulation. Tell me which rungs cause it and why.
2. Write a pytest in tests/ that fails because of this bug. Start it from the
   data file. Run it and show me that it fails for that reason.
3. Only then propose the smallest change to src/plc/ that makes the test pass,
   without breaking the other tests. Run clicknick-cli check.
4. Open Review Changes with clicknick-cli rung apply. Don't stage anything else.
```

The prompt is the whole workflow, so read it before you press <kbd>Enter</kbd>. You can add to it, such as "the size sensor was replaced last month".

## 6. Read the reproduction before you read the fix

The agent works in the Simulator's model of the scan. It uses `why` to trace what holds the output, and steps and forces tags to drive the machine into the bad state. In this run it sent a large box through, cut the power during the sort, and ended with the same values as the operator's file. Its explanation, trimmed:

```text
- State stayed 2 (SORTING), but IsLarge came back False, and DiverterCmd never
  turned on.

The cause is that the two values the sort depends on don't survive a power cut
the same way:
- State (DS5) is retentive and IsLarge (C2) is not.
- R8 is the only rung that latches IsLarge, and it only runs in DETECTING, so
  the box is never measured again.
- R13 needs IsLarge to drive the diverter, so the diverter stays off.
```

Its test started from the data file, cut the power, and failed for that reason:

```text
AssertionError: diverter never fired after the power cut. First scan after power-up:
 *r8: latch(IsLarge) -- blocked State(SORTING)
  r13: out(DiverterCmd) -- IsLarge(False), Manual(False), DiverterBtn(False)
```

When it reports back, check two things:

- **Its explanation matches the operator's story.** The operator said the box sat under the size sensor and the diverter never fired. The cause should explain both.
- **The test fails for the right reason.** Run it yourself: `uv run pytest`, followed by the path of the test the agent wrote. Read the test. It should set the machine up the way it was at the stop, do what the operator did, and check what the operator expected. A test that fails because of a typo proves nothing.

If either one is off, say so and let it try again. This is the cheap place to catch a misunderstanding. The ladder hasn't changed yet.

## 7. Let it propose the fix

With a failing test in hand, the agent edits `src/plc/`, runs the tests until the new one passes and the old ones still pass, and runs `clicknick-cli check`. Then `clicknick-cli rung apply` opens **Review Changes** in ClickNick.

In this run the smallest fix was a tag setting, not a rung. The agent made `IsLarge` retentive in `src/plc/tags.py`, like `State`. Its report also explained why the box sat under the size sensor. After a power cut, the conveyor stays stopped until someone presses Start.

It also reported a second problem that it had not fixed. The timer that holds the diverter out for 2 seconds (R10) starts as soon as the power returns. If the operator presses Start late, the diverter fires and retracts before the box moves. The agent asked whether to fix that too. The answer was yes, so it wrote a second failing test and changed one rung:

```python
with rung(State == SortState.SORTING, Running):  # R10
```

Ask for the next fix only after the agent has finished the current one. Give each fix its own failing test.

## 8. Review each rung and paste it into CLICK

Review Changes draws CLICK's rungs on the left (**In CLICK now**) and the agent's on the right (**After the paste**), the way CLICK draws them. Only what changed is marked: red on the left, green on the right. The screenshot of rung 10 stacks the two panes to fit this page.

1. **Tags first.** If the **Tags** card isn't **Synced**, check the new or changed tags and click **Sync**, so the pasted rungs show their nicknames.

    ![The Tags step of Review Changes with IsLarge marked changed and Ret ticked](../assets/fix-bug-04-tags.png)

2. **Read the rung.** If you don't follow a change, right-click it and choose **Copy this difference**, then paste it into the agent's chat and ask about it.

    ![Rung 10 in Review Changes: In CLICK now in red, After the paste in green with the new Running contact marked](../assets/fix-bug-05-rung.png)

3. **Select the rungs in CLICK** that the bold line names. A strip at the top of CLICK's ladder names them too. Click the rung number at the left of the ladder, not the logic.
4. **Press <kbd>Ctrl</kbd>+<kbd>C</kbd>.** ClickNick compares what you copied with the red rungs. When they match, a green ✓ shows and ClickNick puts the new rungs on the clipboard. When they don't, the bold line says what you copied, and nothing is on the clipboard to paste.

    ![CLICK's ladder with rung 10 selected and ClickNick's strip saying the selection matches](../assets/fix-bug-06-click-strip.png)

5. **Press <kbd>Ctrl</kbd>+<kbd>V</kbd>** in CLICK and wait for the rungs to appear.
6. Click **Next** and work down the program in order.

To leave a difference out, choose **Keep as is** on the left pane before you click **Next**. CLICK keeps what it has there.

## 9. Save, verify, rerun the tests

1. **Save in CLICK.** Each card moves to **Up to date** as CLICK saves what you pasted. The window closes when all of it is in.
2. **Ask the agent to run `clicknick-cli rung verify`.** It checks that every staged rung is in CLICK's save, and names any that are missing.

    ```text
    1 of 1 staged rung is in CLICK (rung apply 15:07).
    ```

3. **Run the tests again:** `uv run pytest`. The save rebuilt `src/plc/` from CLICK, so this time the tests run against what's in the project, not against the agent's edits.

## 10. Take it back to the machine

Copy the `.ckp` back and load it into the PLC the way you normally would. Then watch the machine do the thing that used to fail. The simulation is a model of the program, not of the machine, so the bench test is the last word.

Keep the test. It stays in `tests/` and runs every time anyone touches this program, so this bug can't come back without a test failing.

## What catches a mistake

Each step has a check, so a bad change has to get past several of them before it reaches the machine.

| Mistake | What catches it |
|---|---|
| The agent misread the bug | You read its explanation and the failing test before any fix (step 6) |
| The fix breaks something else | The other tests in `tests/`, and `clicknick-cli check` |
| The change is wrong or larger than you wanted | You review every rung in Review Changes, and skip any difference with **Keep as is** |
| You selected the wrong rungs in CLICK | The <kbd>Ctrl</kbd>+<kbd>C</kbd> check. The new rungs reach the clipboard only when your selection matches |
| A paste went wrong or got missed | `rung verify` after the save, and Review Changes shows what still differs |
| The fix passes offline but not on the machine | You confirm it on the machine (step 10) |

And underneath all of it: **ClickNick never edits your `.ckp`.** Nothing becomes part of the project until you save in CLICK. [Where ClickNick writes.](../help/index.md#where-clicknick-writes)

## Tips

- **Put the workspace under Git.** Every bug fix becomes a commit with its test, its note and the ladder change together.
- **One bug at a time.** Each change gets its own failing test. Small changes are quicker to review.
- **Keep a library of states.** Save a **Startup** state the first time you commission a machine, and a **Recipe** state for each product. **PLC Data...** lists every saved state, so restarting the Simulator from one takes one click, and tests can start from them too.
- **Start smaller if you are new to this.** Ask the agent to explain a rung or trace a tag before you ask it for a fix. See [AI in the workspace](../tour/ai-in-the-workspace.md).

[Review Changes in detail](../help/index.md#review-changes){ .md-button } [The Simulator and Console](../help/index.md#simulator){ .md-button }
