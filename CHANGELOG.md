# Changelog

ClickNick pins the libraries it uses, so its own version number is the only one you need to check.

<!-- How to write an entry. Use this layout, not the one in the bob plugin's `writing` skill.

     Write for someone who decides whether to upgrade, and what to check afterwards. A version has
     up to three parts. Leave out an empty one. Everything else stays in the commit history.

     1. **Check this:** a bug could have left something wrong in the user's CLICK project or files.
        Add a row to "Check your work" too, and never drop a row. Say "a version below X". Name
        an exact version only for a bug that one release had.
     2. **Change this:** a breaking change, and what to do about it.
     3. **What's different:** one or two sentences for each thing that a user will notice. If a
        library's fix changes something for a ClickNick user, say it here.

     Leave out a form that hardly anyone writes. The GitHub release notes are the same text. -->

## Check your work

Upgrading doesn't fix what is already in your CLICK project. Find the version you used, and check every row with a **higher** number. `src/plc` is the ladder source in your ClickNick workspace.

| Used a version below | If you | Check in CLICK |
|---|---|---|
| **0.33.1** | pasted rungs from ClickNick | Drums with a jump step, text copied into TXT, and Receive. An address may be missing. |
| **0.29.0** | pasted rungs from `src/plc` | Send and Receive that start at an XD or YD on the other device. It may be the wrong register. |
| **0.28.0** | pasted rungs from `src/plc` | Math formulas. The order of the operations may be wrong. |
| **0.27.0** | pasted rungs with comments | Characters such as `é`, `°` or `→` in the comments. They became plain letters or `?`. |
| **0.26.0** | pasted rungs from `src/plc` | Constants such as 14 or 30, whose hex form has an E, copied or filled into DH or copied into YD. Text with a double quote in it. Copies between TXT and a number register. Sums, averages, minimums and maximums over addresses that skip, such as X001 and X003. |
| **0.24.0** | pasted Math with a whole number outside -32768 to 32767 | Open the project in ClickNick. It lists these rungs under **Paste Again**. |
| **0.24.0** | used Fill Down, Clone or Add Block on timers or counters | Address comments. They may have block tags that don't belong there. |
| **0.24.0** | ran `clicknick-cli tag apply` | Address comments. Text may be missing. |
| **0.24.0** | saved a Data View in ClickNick | Each row still shows its address. |
| **0.23.3** | pasted back rungs that ClickNick had read from a CLICK project | The wiring of branches. |

## v0.33.1 (2026-12-30)

**Check this:** Pasted rungs with a version below 0.33.1? Check drums with a jump step, text copied into TXT, and Receive. CLICK may have dropped an address. Upgrading doesn't fix rungs that you already pasted.

**What's different:**

- Pasted rungs keep all their addresses.
- Each workspace keeps its own Simulator settings when you switch between workspaces.
- Rows pasted into a Data View keep their New Values. If ClickNick refuses one, it says which and why.
