# HEINZisDead // LAST TRANSMISSION

A dead man's switch that runs itself. No subscription, no company, no honor system.

- **The engine** (`engine/switch.py`) runs every morning on GitHub Actions, free.
- **The site** (`docs/`) is public on GitHub Pages: a live signal while Heinz is alive, a flatline and the transmission once he isn't.
- **The envelopes** (`docs/vault/*.enc`) are AES-256 encrypted. They sit in public and nobody can read them. Each person's key is made by the engine from one master key and emailed to them on their release day, inside a link that opens only their envelope.

## How it decides

| Silence | What happens |
|---|---|
| Day 30 | Email to Heinz: **SIGNAL CHECK**. Reply with anything to reset. Reminds every 3 days. |
| Day 43 | **FINAL WARNING** |
| Day 44 | Switch fires. Site flatlines. |

## The release schedule (after it fires)

| Stage | When | To | What |
|---|---|---|---|
| SIGNAL LOST | Day 0 | Everyone | He set this up himself. The Keepers know what to do. |
| THE PRACTICAL | Day 0 | Keepers | Read Me First, Keeper Protocol, practical affairs |
| EPITAPH | Day 0 | Public | Appears on the site |
| ENVELOPES | Day 30 | Each person | Their own envelope only |
| THE FLY ON THE WALL | Day 90 | Keepers | Share D of the split key. Any 2 of 4 shares open the archive. |
| LAST DROP | First May 31 at least 7 days after | Public + everyone | The final track, on the site |

**False alarm?** Reply to any HEINZisDead email or run the Pulse button. Everything stops, and anyone who already heard gets "FALSE ALARM. I'm alive."

## Check in (staying alive)
Any of these resets the clock:
1. Reply to the SIGNAL CHECK email (easiest, it only asks once a month).
2. Send any email with **HEINZisDead** in the subject.
3. GitHub app → this repo → Actions → Last Transmission → Run workflow → `pulse`.

## One-time setup
1. **Pages:** Settings → Pages → Deploy from branch → `main` / `docs`.
2. **Gmail app password:** Google Account → Security → 2-Step Verification on → App passwords → create "HEINZisDead".
3. **Master key:** open `/seal.html` on the site → Generate a new master key. Save it in your password manager. Put its fingerprint in `docs/transmission.json`.
4. **Secrets:** Settings → Secrets and variables → Actions → New repository secret:
   - `GMAIL_ADDRESS` your Gmail
   - `GMAIL_APP_PASSWORD` from step 2
   - `MASTER_KEY` from step 3
   - `RECIPIENTS` the filled-in `recipients.template.json` (names + emails, never committed)
   - `SHARE_D` from `/keys.html#split` (card D)
5. **Test:** Actions → Last Transmission → Run workflow → `test`. Every message lands in your inbox only, plus a systems check listing anything missing.
6. **Go live:** set `"armed": true` in `docs/transmission.json`.

## Writing
Open `/seal.html`, pick a codename, write, attach a voice memo or track, Seal. Upload the `.enc` file to `docs/vault/`. Re-seal any time; the newest upload wins.

## Fail-safes (built in)
| What could break | What happens instead |
|---|---|
| GitHub pauses the schedule after 60 quiet days | Every run re-enables its own workflow, and the engine commits daily. |
| GitHub skips a scheduled run | It runs twice a day, and every run catches up on anything that's due. |
| A run crashes | It retries itself after 5 minutes, then again at the next run. Each message is recorded only once it's sent, so nobody gets duplicates. |
| Gmail dies (app password revoked, account locked or deleted) | The pulse check is skipped and the clock keeps running. Mail goes out through the backup route (`SMTP2_*` secrets). |
| A send fails or bounces | Three tries per route, then it retries daily. The Keepers get a **DELIVERY REPORT** naming anyone the machine couldn't reach, so they can reach that person by hand. |
| A recipient has no email | It's listed in the monthly check now, and in the Keepers' delivery report later. |
| Someone else carries your phone | Phone pulses count for only 90 days after your last personal check-in. At day 76 you get a HUMAN CHECK-IN NEEDED email. |
| Bad RECIPIENTS JSON | The switch still fires and the site still flatlines. Messages use codenames, and the monthly check flags it. |
| Everything online fails | Keepers hold printed cards with the site URL. The site and its public timeline are the passive channel. |

### Backup mail route (secrets)
`SMTP2_HOST`, `SMTP2_PORT` (587 or 465), `SMTP2_USER`, `SMTP2_PASS`, `SMTP2_FROM`. Use a second Gmail with its own app password (`smtp.gmail.com`, 587), or any free SMTP relay.

## Keeping it alive after you're gone
- The engine commits once a day, so GitHub never pauses the schedule.
- In Google Inactive Account Manager, set the timeout to 18 months and **do not** let it delete the account, or Gmail can't send the late stages.
- Changing your Google password revokes the app password. Make a new one and update the secret.
- A monthly SYSTEMS CHECK email on the 1st lists anything missing (unsealed envelopes, missing emails).

## Automatic heartbeat from the iPhone (Health + motion)
A Shortcuts automation checks Apple Health every evening. If you moved today, it sends a pulse. If the phone shows no movement, it stays quiet and the normal email ladder takes over.

1. GitHub → Settings → Developer settings → Fine-grained tokens → Generate. Repository: heinzisdead only. Permission: Actions = Read and write. Longest expiry allowed.
2. Shortcuts → Automation → New → Time of Day, 9:00 PM, Daily, **Run Immediately**.
3. Actions:
   - Find Health Samples where Type is Steps, Start Date is in the last 1 day → Calculate Statistics: Sum.
   - If Sum is greater than 300:
     - Get Contents of URL `https://api.github.com/repos/adamhintze-ship-it/heinzisdead/actions/workflows/transmission.yml/dispatches`
       - Method POST · Headers: `Authorization: Bearer <token>`, `Accept: application/vnd.github+json`
       - Request Body JSON: `ref` = `main`, `inputs` = { `action`: `pulse`, `source`: `iphone-health: <Sum> steps` }
4. Run it once by hand and check the Actions tab for a green run.

If the token expires or the phone is lost, nothing breaks: you just get the SIGNAL CHECK email at day 30 and reply.
