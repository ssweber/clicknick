# Getting started

Open your project in CLICK Programming Software, save it, then start ClickNick. It finds the open project and shows the connection near the top of the window.

![ClickNick main window connected to a CLICK project, with Check Program, Simulate and Review Changes](assets/main-window.png)

## 1. Try nickname autocomplete

Open an instruction dialog in CLICK and start typing a nickname. Pick a result and ClickNick inserts the address. Matching works on prefixes, contained text, or abbreviations; hover a result to see its comment.

![Nickname autocomplete in a CLICK instruction dialog](https://github.com/user-attachments/assets/3a1cdff9-c425-46b7-8b90-4a357d43b6d3)

## 2. Check the saved ladder

Click **Check Program**. Findings are grouped by severity, with the rung they point at and a hint where there is one. It reads the last save, so save in CLICK after editing.

## 3. Run it offline

Open **Simulate** to run the saved program without a PLC. Flip inputs and force outputs on the drawn hardware, step scans, and use the Console pane at the bottom to inspect tags or ask `why` a tag is on or off. Nothing here touches the controller.

## 4. Pick a workspace folder

A workspace is a folder that links up with your open project. ClickNick fills it with your ladder (as Python) after every save. Anything you add, tests, notes, fixtures, stays. Until you pick a folder, ClickNick uses a temporary one, which is enough for checks and the Console. When you want the work to stay with the machine, open **Options > View/Setup Workspace...** in the Workspace group. The first time, ClickNick asks whether to keep the workspaces of all your PLCs in one folder, such as `Documents\ClickNick`, or to let you choose a folder for each PLC. ClickNick remembers which folder goes with which project.

[Start the tour](tour/simulator.md){ .md-button .md-button--primary } [Help](help/index.md){ .md-button }
