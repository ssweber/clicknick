# Simulate your CLICK PLC without the hardware

**Tour 1 of 6**

The panel isn't wired yet, or the machine is two hours away. Run the saved program on your laptop instead.

Click **Simulate**. ClickNick draws your CPU and modules from System Configuration, with a switch on every input, an LED on every output and a box on every analog channel. Flip the CPU to **RUN** and work the switches.

- **Force any point** from its right-click menu, or double-click an output.
- **STEP** advances one scan at a time. **RUN** runs in real time, or faster.
- **It answers Modbus** at `127.0.0.1:502`, like the real PLC, so the Data View Editor or an HMI can connect.
- **Start from the machine's state** with a data file read from the PLC. [More.](../help/index.md#plc-data-file)

![ClickNick Simulator: pressing Start does nothing, the Console's why and how queries explain it, the panel's switches start the motor, right-clicking the output shows its simplified logic, and a force stops it](../assets/simulator.gif)

Open **Simulate** and use the **Console** pane at the bottom to question the program. Start with `why`: it traces what's holding a tag on, off, or blocked, which is usually the first troubleshooting question anyway.

`how` is the experimental one. It searches for the inputs that reach a state you name, and it can take a few minutes. [More on the Console.](../help/index.md#the-console)

The Simulator, its Console, the Data View Editor and AI agents all drive the same simulated PLC. Nothing you do here touches the machine.

This is a model of the program, not the PLC. It knows only the wiring and sensor timing your tag comments declare or you add with bench links, nothing of network behavior, and analog values are whatever you feed it. Interrupts, PID, and high-speed instructions are not yet supported. What it tells you about the ladder is real. Confirm it on the machine.

---

**[Next: Stop memorizing addresses →](autocomplete.md)**
