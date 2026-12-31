# Changelog

ClickNick pins the libraries it uses, so its own version number is the only one you need to check.

<!-- How to write an entry. Use this layout, not the one in the bob plugin's `writing` skill.

     Between releases, add entries under `## Unreleased`, above the newest version.

     Write for someone who decides whether to upgrade, and what to check afterwards. A version has
     up to three parts. Leave out an empty one. Everything else stays in the commit history.

     1. **Check this:** a bug could have left something wrong in the user's CLICK project or files.
        Add it to "Check your work" at the end too, and never drop a row. Say "a version below X".
        Name an exact version only for a bug that one release had.
     2. **Change this:** a breaking change, and what to do about it.
     3. **What's different:** one or two sentences for each thing that a user will notice. If a
        library's fix changes something for a ClickNick user, say it here.

     Leave out a form that hardly anyone writes. The GitHub release notes are the same text. -->

## v0.33.1 (2026-12-30)

**Check this:** Pasted rungs with a version below 0.33.1? Check drums with a jump step, text copied into TXT, and Receive. CLICK may have dropped an address. Upgrading doesn't fix rungs that you already pasted. If you used earlier versions, see [Check your work](#check-your-work).

**What's different:**

- Pasted rungs keep all their addresses.
- Each workspace keeps its own Simulator settings when you switch between workspaces.
- Rows pasted into a Data View keep their New Values. If ClickNick refuses one, it says which and why.

## Check your work

Upgrading doesn't fix what is already in your CLICK project.

1. Save the project in CLICK and connect ClickNick to it. If a **Paste Again** message opens, do what it says. It finds some faults that you can't see in CLICK.
2. Find the **oldest** version of ClickNick that you used on the project, and check every row with a higher number.

`src/plc` is the ladder source in your ClickNick workspace. An AI assistant may have edited it or pasted from it for you.

| Used a version below | If you | Check in CLICK |
|---|---|---|
| **0.33.1** | pasted rungs | Drums with a jump step, text copied into TXT, and Receive. An address may be missing. |
| **0.32.0** | synced tags from `src/plc` that have a default | Addresses with both an Initial Value and Retentive on. CLICK ignores that initial value. |
| **0.29.0** | pasted rungs from `src/plc` | Send and Receive that start at an XD or YD on the other device. XD1 became XD2, and XD2 became XD4. XD0 and YD0 are right. |
| **0.28.0** | pasted rungs from `src/plc` | Math formulas. The order of the operations may be wrong. On DH registers, a 10 may run as 10h, which is 16. |
| **0.27.0** | pasted rungs with comments | Comments with characters such as `é`, `°` or `→`. They may have become `e`, `?` or `->`, or text may be missing. |
| **0.26.0** | pasted rungs from `src/plc` | Copies and Fills into DH or YD of a constant such as 14 or 30, whose hex form has an E. Text with a double quote in it. Copies between TXT and a number register. Math over a range, such as a sum or an average, that should skip an address: X001 and X003 became X001 to X003, so X002 counts too. |
| **0.24.0** | pasted rungs that ClickNick had read from CLICK | Missing branches. Send and Receive that changed to CPU Port 2 or to slave ID 1. |
| **0.24.0** | edited or synced addresses, or saved Data Views | Address comments with missing text, or with block tags such as `<Pumps>` that don't belong there. Data View rows that lost their address. |
