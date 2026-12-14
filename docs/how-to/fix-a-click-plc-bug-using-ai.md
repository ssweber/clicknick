# Fix a CLICK PLC bug using AI

A step-by-step how-to, from an operator's report to a tested fix in CLICK. With this workflow, you find and fix the bug faster, and with more confidence that you got it right:

- [Save the PLC's data and the project at the machine](#1-save-the-plcs-data-and-the-project-at-the-machine)
- [Open the project at your desk](#2-open-the-project-at-your-desk) and [create a permanent workspace](#3-create-a-permanent-workspace)
- [Load the PLC's data in the Simulator and save it as a bug](#4-load-the-plcs-data-and-save-it-as-a-bug)
- [Give the agent the prompt](#5-start-the-agent-and-paste-the-prompt), [check how it traced the bug](#6-check-how-the-agent-traced-the-bug) and [let it fix the logic](#7-let-it-fix-the-logic)
- [Review each changed rung and paste it into CLICK](#8-review-each-rung-and-paste-it-into-click)
- [Load the fixed project into the PLC](#9-take-it-back-to-the-machine)

The agent never touches the PLC or the `.ckp`. It works in the workspace, a folder of Python files that ClickNick generates from your project. Every rung it changes comes back through **Review Changes**, where you check it before it goes into CLICK.

The screenshots and agent answers on this page are from bench testing pyrung's [conveyor example](https://github.com/ssweber/pyrung/blob/main/examples/click_conveyor.py), but this debugging workflow is being used in a real manufacturing plant. The operator's report:

> The power blipped, and this large box that was under the size sensor just went right through after!

![The ClickConveyor sorter from above, with the large box under the size sensor when the power was cut](../assets/fix-bug-00-conveyor.svg)

## What you need

- **At the machine:** the PC that runs CLICK Programming Software, and a USB stick. It does not need internet.
- **At your desk:** a computer with internet, [CLICK Programming Software](https://www.automationdirect.com/clickplcs/free-software/free-click-software), [ClickNick](../install.md) and a coding agent, such as [Claude Code](https://claude.com/claude-code). Any agent that runs in a folder and can run commands works.

## 1. Save the PLC's data and the project at the machine

Do this while the machine is still in the faulted state, if you can. Any data is better than none.

1. **Read the data.** In CLICK, choose **PLC > Read Data from PLC...**, click **All**, then **Read**.

    ![CLICK's Read Data from PLC dialog with every memory type ticked](../assets/fix-bug-01-read-data.png)

2. **Copy the project.** Copy the `.ckp` that matches the program running in the PLC.
3. **Write down what the operator saw.** Use their words. Note what they did, what they expected and what happened, plus the time, the mode and any alarm on the HMI.

Put all three on the stick.

## 2. Open the project at your desk

1. Open the `.ckp` in CLICK Programming Software and save it once.
2. Start ClickNick. It connects to the open project.

## 3. Create a permanent workspace

If you haven't already set up a workspace for this PLC, open **Options > View/Setup Workspace...** in the **Workspace** group of ClickNick's main window. Set up a folder such as `Documents\ClickNick\ClickConveyor`. Until you do, ClickNick uses a temporary folder that gets deleted when you exit CLICK.

You do this once for each project. The next time you open the project, ClickNick connects the same folder. [Workspace setup in detail](../help/index.md#workspace-files)

## 4. Load the PLC's data and save it as a bug

1. In ClickNick, click **Simulate**. In the Simulator, choose **PLC Data... > Browse...** and pick the data file on the stick.
2. ClickNick asks what this state is. Choose **Bug** and give it a short name.
3. Type the operator's report as the note, in their words.
4. Click **Save and copy prompt**.

![The Save machine state dialog with Bug selected, a name, the date from the file and the operator's report](../assets/fix-bug-03-save-state.png)

ClickNick copies the data file and your note into the workspace's `tests/data/` folder, and puts the prompt for the agent on your clipboard.

![The Simulator's CPU and first I/O card, with the inputs from the PLC data switched on](../assets/fix-bug-03-simulator.png)

*The Simulator, started from the PLC's data.*

## 5. Start the agent and paste the prompt

Open a terminal in the workspace folder and start the agent there.

```text
cd "C:\Users\you\Documents\ClickNick\ClickConveyor"
claude
```

ClickNick has already set this folder up for an agent.

Paste the prompt with <kbd>Ctrl</kbd>+<kbd>V</kbd>. It asks the agent to find the cause and write a failing test before any fix:

```text
An operator reported a bug. Their report is in
tests/data/2026-12-13-bug-large-box-not-diverted-after-power-cut.md, and the machine's
state is the .csv beside it, loaded in the Simulator.

1. Reproduce it in the simulation. Tell me which rungs cause it and why.
2. Write a pytest in tests/ that fails because of this bug. Start it from the
   data file. Run it and show me that it fails for that reason.
3. Only then propose the smallest change to src/plc/ that makes the test pass,
   without breaking the other tests. Run clicknick-cli check.
4. Open Review Changes with clicknick-cli rung apply. Don't stage anything else.
```

The prompt is the whole workflow, so read it before you press <kbd>Enter</kbd>.

## 6. Check how the agent traced the bug

The agent simulates the bug. It runs the program from the PLC's data, does what the operator did, and traces the logic back to the rungs that cause it. Then it writes a test that fails the same way. A test is a short script that sets up the machine, runs scans and checks an output. When the agent reports back, check two things:

- **The cause fits what the operator saw.** Here, it should explain why the diverter didn't fire.
- **The test fails for the right reason.** Run it yourself with `uv run pytest`. It should start from the PLC's data, do what the operator did, and check what the operator expected.

In our example, the agent's trace, trimmed:

```text
- State (DS5) is retentive and IsLarge (C2) is not.
- R8 is the only rung that latches IsLarge, and it only runs in DETECTING, so
  the box is never measured again.
- R13 needs IsLarge to drive the diverter, so the diverter stays off.
```

## 7. Let it fix the logic

The agent changes the ladder until the new test passes and every earlier test still passes. Then it opens **Review Changes** in ClickNick.

In our example, the fix wasn't a rung at all. The agent made `IsLarge` retentive, like `State`. It also found a problem with the diverter timer and asked before it fixed that one.

Ask for the next fix only after the agent has finished the current one. Give each fix its own failing test.

## 8. Review each rung and paste it into CLICK

**Review Changes** shows CLICK's rungs on the left and the agent's on the right. Changes are red on the left and green on the right.

1. **Tags first.** If the **Tags** step isn't **Synced**, check the new or changed tags and click **Sync**, so the pasted rungs show their nicknames.

    ![The Tags step of Review Changes with IsLarge marked changed and Ret ticked](../assets/fix-bug-04-tags.png)

    *The first fix: `IsLarge` is now retentive.*

2. **Read the rung.** If you don't follow a change, right-click it and choose **Copy this difference**, then paste it into the agent's chat and ask about it.

    ![Rung 10 in Review Changes: In CLICK now in red, After the paste in green with the new Running contact marked](../assets/fix-bug-05-rung.png)

    *The second fix: a `Running` contact on rung 10, so the diverter timer waits until someone presses Start.*

3. **In CLICK, insert an empty rung, or select the rungs you're replacing** by clicking their numbers on the left.
4. **Press <kbd>Ctrl</kbd>+<kbd>C</kbd>.** ClickNick checks what you copied. When it matches, ClickNick puts the new rungs on the clipboard. When it doesn't, **Review Changes** says what you copied, and nothing is on the clipboard to paste.

    ![CLICK's ladder with rung 10 selected and ClickNick's strip saying the selection matches](../assets/fix-bug-06-click-strip.png)

5. **Press <kbd>Ctrl</kbd>+<kbd>V</kbd>** in CLICK and wait for the rungs to appear.
6. Click **Next** and work down the program in order.

To leave a difference out, choose **Keep as is** on the left pane before you click **Next**. CLICK keeps what it has there.

When you've pasted everything, save in CLICK. **Review Changes** closes when the project matches the proposed changes. Then run the tests again with `uv run pytest`. The save rebuilt `src/plc/` from CLICK, so this time the tests check what's in the project.

## 9. Take it back to the machine

Copy the `.ckp` back and load it into the PLC the way you normally would. Then watch the machine do the thing that used to fail.

Keep the test. It stays in `tests/` and runs every time anyone touches this program, so this bug can't come back without a test failing.

## What catches a mistake

Each step has a check, so a bad change has to get past several of them before it reaches the machine.

| Mistake | What catches it |
|---|---|
| The agent misread the bug | You read its explanation and the failing test before any fix (step 6) |
| The fix breaks something else | The other tests in `tests/`, and `clicknick-cli check` |
| The change is wrong or larger than you wanted | You review every rung in **Review Changes**, and skip any difference with **Keep as is** |
| You selected the wrong rungs in CLICK | The <kbd>Ctrl</kbd>+<kbd>C</kbd> check. The new rungs reach the clipboard only when your selection matches |
| A paste went wrong or got missed | **Review Changes** stays open after you save, showing you what still differs |
| The fix passes offline but not on the machine | You confirm it on the machine (step 9) |

And underneath all of it: **ClickNick never edits your `.ckp`.** Nothing becomes part of the project until you save in CLICK. [Where ClickNick writes.](../help/index.md#where-clicknick-writes)

## Tips

- **Put the workspace under Git.** Every bug fix becomes a commit with its test, its note and the ladder change together.
- **Start smaller if you are new to this.** Ask the agent to explain a rung or trace a tag before you ask it for a fix. See [AI in the workspace](../tour/ai-in-the-workspace.md).

[Review Changes in detail](../help/index.md#review-changes){ .md-button } [The Simulator and Console](../help/index.md#simulator){ .md-button }
