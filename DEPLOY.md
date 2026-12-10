# Running the bot on a cloud server

Run the bot on a small rented server instead of your PC. It stays online 24/7, everyone you
give an account to can use it any time, and your PC can be off.

**Cost:** about $6 a month for the server, plus about $10–15 a year if you buy a domain.

Everything below is done in your web browser and, for the optional data move, PowerShell.

---

## 1. Create the server (DigitalOcean)

1. Sign up at https://www.digitalocean.com (needs a card).
2. Click **Create → Droplets**.
3. Choose:
   - **Region:** New York (closest to the stock exchanges)
   - **Image:** Ubuntu **24.04 (LTS)**
   - **Size:** Basic → Regular → **$6/month** (1 GB RAM). The setup adds extra swap memory so
     building the bot fits. If you want faster updates, the $12 (2 GB) size is roughly twice as
     quick to build.
   - **Authentication:** Password. Make it long (16+ characters) and save it in a password
     manager. This is the key to the whole server.
   - **Hostname:** `kingarthur-bot`
   - Optional: tick **Automated backups** (about $1–2/month). It's a second safety net on top
     of the bot's own daily database backups.
4. Click **Create Droplet** and wait about a minute. Write down its **IP address**
   (for example `164.92.10.25`).

## 2. Run the setup

1. Click the droplet's name → **Access** → **Launch Droplet Console**. A black terminal window
   opens in your browser, already logged in as `root`.
2. Paste this whole line and press Enter:

   ```bash
   curl -fsSL https://raw.githubusercontent.com/LittleChromy/day-trading-bot/claude/wonderful-keller-q7vjna/deploy/setup-server.sh -o setup.sh && bash setup.sh
   ```

3. It updates the server, installs Docker and a firewall, then asks:

   | Question | What to type |
   |---|---|
   | Domain | Press **Enter** for now (you get a free temporary address like `164-92-10-25.sslip.io`). Use your own domain later, see step 5. |
   | Alpaca API key / secret | Your **paper** keys (key starts with `PK`) |
   | Admin username / password | The login you'll use on the website |
   | Your email | For the SEC insider data. Press Enter to skip. |
   | Discord webhook link | Press Enter to skip, or paste it |
   | Auto-trading ON? | `y` to keep your two-week test running |

   The secret keys aren't shown while you type. That's normal.

4. The first build takes 5–15 minutes. At the end it prints your address:

   ```
   ==> Done! Your bot is at:  https://164-92-10-25.sslip.io
   ```

5. Open that address and log in. The padlock certificate can take a minute or two the first
   time; if the browser warns, wait and refresh.

## 3. (Optional) Bring your accounts and trades from your PC

Skip this to start fresh. To keep everything:

On your **PC**, in PowerShell, with Docker Desktop running:

```bash
cd ~\Documents\day-trading-bot
```

```bash
docker compose exec -T postgres pg_dump -U trading_user -d day_trading_bot --no-owner --no-privileges -f /tmp/backup.sql
```

```bash
docker compose cp postgres:/tmp/backup.sql .\backup.sql
```

Send it to the server (replace the IP with yours; it asks for the server's root password, and
`yes` the first time to trust the server):

```bash
scp .\backup.sql root@164.92.10.25:/root/backup.sql
```

Then in the **Droplet Console**:

```bash
tradingbot restore /root/backup.sql
```

Type `RESTORE` to confirm. Log in again with your PC accounts (the admin password from your PC,
not the one you typed during setup).

## 4. Stop the bot on your PC

Only one copy should run. If both run, every account trades twice. On your PC:

```bash
cd ~\Documents\day-trading-bot
```

```bash
docker compose down
```

Your PC data stays on the PC; `docker compose up -d` would start it again.

## 5. Your own web address (when you're ready)

1. Buy a domain, e.g. `kingarthurstradingbot.com`, at Cloudflare, Namecheap or Porkbun.
2. In the registrar's **DNS** settings add two records pointing at the server's IP:

   | Type | Name | Value |
   |---|---|---|
   | A | `@` | `164.92.10.25` |
   | A | `www` | `164.92.10.25` |

   (On Cloudflare, set the cloud icon to **DNS only**, grey, so the certificate can be issued.)
3. Wait 5–30 minutes, then in the Droplet Console:

   ```bash
   tradingbot settings
   ```

   Change the `DOMAIN=` line to your domain (no `https://`), save with **Ctrl+O, Enter**, exit
   with **Ctrl+X**. The bot restarts and gets a certificate for the new address.
4. Give people `https://kingarthurstradingbot.com`.

## Day to day

Open the Droplet Console (or `ssh root@YOUR-IP` from PowerShell) and use:

| Command | What it does |
|---|---|
| `tradingbot status` | Is everything running? |
| `tradingbot url` | Prints the website address |
| `tradingbot logs` | Live bot activity (Ctrl+C to stop watching) |
| `tradingbot settings` | Edit the settings file, then applies it |
| `tradingbot update` | Installs the newest version of the bot |
| `tradingbot backup` | Database backup now (one also runs every night, 14 kept) |
| `tradingbot restore FILE` | Put a backup back |
| `tradingbot restart` | Restart everything |

The bot starts by itself after a server reboot. Security updates install automatically.
Reset a forgotten website password with
`cd /opt/day-trading-bot && docker compose exec backend python manage.py set-password <username>`.

## What's protecting it

- Only the website (ports 80/443) and SSH are reachable; the database and bot internals are not.
- HTTPS everywhere, with certificates renewed automatically.
- Repeated wrong SSH passwords get blocked (fail2ban); repeated wrong website passwords get
  blocked per visitor for 15 minutes.
- Random database password and session key, generated on the server and stored only in
  `/opt/day-trading-bot/.env`.
- Normal accounts trade simulated money only; only the admin account can use Alpaca.

Keep the server's root password and the `.env` file private. Anyone with either controls the bot.
