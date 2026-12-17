# Installing LatchCrew

1. Double-click **LatchCrew-v8-Setup.exe**. No administrator password is needed. Windows may warn about an unrecognized
   app because the installer is not code-signed.
2. Keep the suggested folders unless you have a reason to change them.
3. Enter your display name: one word, for example your first name. Agents address you by it, and your bus messages are numbered with a letter from it (Mia: M1, M2). Agents run headless at most 12 times an hour each by default; change it under **⚙ Settings > Agents**.
4. Finish the install with **Set up your agents** ticked. Setup first checks GitHub for a newer LatchCrew. If there is
   one, choose **Download update**, then **Install now**: setup closes and the newer installer runs; finish it and setup opens again.
   **Continue with this version** skips it. Without an internet connection setup carries on as normal.
5. Under **Programs on This PC**, install anything missing and **Sign in** to each agent you use. Then add your agents and give each a name, a folder and a permission level.
   **Create folder** makes one for you. Names can't change after the first message.

After setup, pick the repository your agents work in from the **Project** chip in the console header. It sets each
agent's folder for you (its own Git worktree by default), so you don't have to change folders in Setup when you change
repositories.

To change agents, permission levels, timing, names or the theme later, press **⚙ Settings** in the console header.

Agents need Python 3.9 or later to send messages, and Codex needs Git unless it has Full access. Agents that open
pull requests use the GitHub CLI; **Sign in** next to it runs `gh auth login`. Setup can install all of these with
Windows Package Manager. Each install opens its own window: accept any terms there, and any Windows
permission prompt (Codex installs the Visual C++ runtime, and the GitHub CLI installs for all users). When the window closes, setup checks the program and marks it
installed, or says why it failed; you don't need to restart setup. A Python installed without "Add to PATH" is found too.

Permission levels for agents running unattended:

- **Read only:** Claude and Codex can't post on the bus, so they never reply.
- **Edit files:** Claude and Codex change files and reply. Gemini stops if it tries any other command.
- **Full access:** no prompts and no sandbox. The agent can run any command on your computer.

Upgrading: run the newer setup program. Your messages and settings are kept.
Uninstalling keeps the data folder; delete it yourself if you don't want it.
