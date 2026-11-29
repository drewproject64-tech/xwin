# xwin

xwin is a Telegram bot for tracking one daily goal. Its three main buttons are **Set a Goal**, **Mark Complete**, and **View Progress**.

## Run the bot

1. Create the bot with [BotFather](https://t.me/BotFather) and upload the xWin profile image.
2. Set `BOT_TOKEN` as a private environment variable on your host.
3. Run `python3 bot.py` with Python 3.10 or newer. The bot uses the Python standard library, so no dependency installation is required.

Run one polling process per bot token. On startup, the program sets the display name, About, description, and commands in Telegram. It switches the bot to long polling and keeps any queued updates.

Goals and check-ins use SQLite. The default database is `data/xwin.sqlite3`. On a host with an ephemeral filesystem, set `XWIN_DB_PATH` to a file on a persistent volume so data survives redeployments. Daily check-ins use UTC. Editing your goal keeps your past check-ins. The current streak includes consecutive check-ins through today or yesterday.

## Check before promoting

Open the bot in private chat and try `/start`, all three buttons, and a second check-in on the same day. Restart the process and confirm the goal and check-in remain visible. Verify the profile photo and text in Telegram on mobile and desktop.
