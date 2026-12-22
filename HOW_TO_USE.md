# How to use DiaCare AI

## The short version

There are two files that start DiaCare AI. Double-click the one you need:

| File | Who can use DiaCare | Use it when |
|------|---------------------|-------------|
| **`start_pc_only.bat`** | This computer only | You work on this computer and nothing else needs to connect |
| **`start_pc_and_phone.bat`** | This computer **and** phones or other computers on the same Wi-Fi | You want the Android app, the QR code, or a second device |

Apart from that they do the same thing. The first time, they install what is missing (a few minutes, needs
internet). Every time after that they start DiaCare within seconds and open it in your browser at
<http://127.0.0.1:8000>.

Run only one of them at a time. If you are not sure which, `start_pc_and_phone.bat` covers both cases.
`start_pc_only.bat` is the more private choice: with the other one, anyone on the same Wi-Fi can open the
sign-in page, and the demo passwords are public.

Sign in with a demo account. The password for all of them is `Demo@1234`.

| Role | E-mail |
|------|--------|
| Patient | `patient@diacare.demo` |
| Doctor | `doctor@diacare.demo` |
| Administrator | `admin@diacare.demo` |

To stop DiaCare, close the black window, or click in it and press `Ctrl+C`.

The only thing you install yourself is **Python 3.10 or newer** from <https://www.python.org/downloads/>.
In the installer, tick **"Add python.exe to PATH"**.

---

## When to use what

| I want to... | Use | How |
|---|---|---|
| Use DiaCare on this computer | `start_pc_only.bat` | Double-click it |
| Use DiaCare on this computer and on a phone or another PC | `start_pc_and_phone.bat` | Double-click it. On the phone, scan the QR code on the sign-in page, or type the address it prints into the browser |
| Stop DiaCare | – | Close the black window, or press `Ctrl+C` in it |
| Use DiaCare as an app on an Android phone | `dist\DiaCare_AI.apk` with `start_pc_and_phone.bat` | See [The Android app](#the-android-app) |
| Rebuild the Android app after changing it | `scripts\build_apk.bat` | Double-click it |
| Get a computer ready in advance, without starting DiaCare | `scripts\setup.bat` | Double-click it |
| Show model training, or retrain after changing the training code | `scripts\train_model.bat` | Double-click it (about 2 minutes) |
| Check that everything still works after changing code | `scripts\run_tests.bat` | Double-click it (one to two minutes) |
| Create an account, reset a password, remove the demo data | `scripts\manage.bat` | From a Command Prompt, see [manage.bat](#scriptsmanagebat) |
| Install on a computer that has no internet | `scripts\make_offline_bundle.bat` | See [No internet on the other computer](#no-internet-on-the-other-computer) |
| Use a different port | either start file with `--port 9000` | From a Command Prompt, for example `start_pc_only.bat --port 9000` |
| Start again with fresh demo data | either start file | Close DiaCare, delete the `instance` folder, start again |
| Move the project to another computer | either start file | Copy the folder **without `.venv`** and without `android\.tools`, then start it there |

You can ignore the `scripts` folder completely for normal use. Nothing in it is needed to run DiaCare.

---

## What the two start files do

Each step is skipped when it is already done, so it is safe to start as often as you like.

1. **Check the folder is complete.** If you started from inside a `.zip`, you are told to extract first.
2. **Create a private Python environment** in a folder named `.venv` (first run only). Nothing is installed
   system-wide. If `.venv` was copied from another computer and does not work, it is rebuilt.
3. **Install the packages** DiaCare needs: Flask, waitress, pypdf and fpdf2, about 12 MB. This happens on the
   first run, and again only if `requirements.txt` changes.
4. **Create the database and the demo data**, if there is no database yet.
5. **Start DiaCare** and open the browser. If DiaCare is already running in another window, that one is
   opened instead of starting a second copy.

`start_pc_and_phone.bat` does all of that and one thing more: it accepts connections from other devices on
the same network. It prints the address for them, for example
`From another device on this network: http://192.168.1.20:8000`, and shows a QR code for the phone, both in
the black window and on the sign-in page. Things to know about it:

- The first time, Windows asks whether to allow Python through the firewall. Allow it.
- The connection is plain http, and everyone on that network can reach the sign-in page. Use it for
  demonstrations, not with real patient data.
- If a `start_pc_only.bat` window is still open, close it first. Otherwise this one has to use another port.

Options, typed after the file name in a Command Prompt. They work with both files:

| Option | What it does |
|---|---|
| `--port 9000` | Use port 9000 instead of 8000. If the port is busy, the next free one is used and printed |
| `--no-browser` | Start without opening the browser |
| `setup` | Do steps 1 to 4 only, do not start (same as `scripts\setup.bat`) |
| `setup full` | The same, and also install scikit-learn for retraining |

**How to open a Command Prompt in the project folder:** open the DiaCare folder in File Explorer, click the
address bar, type `cmd` and press Enter. Then type the command, for example `start_pc_only.bat --port 9000`.

---
## The Android app

`dist\DiaCare_AI.apk` is a small Android app (about 33 KB, Android 8.0 or newer). It shows DiaCare AI on the
phone like any other app, remembers which computer to talk to, lets you **photograph a lab report with the
phone's camera**, and saves the PDF summary to the phone's Downloads.

DiaCare AI itself still runs on the computer: the database, the model and the text recognition are there.
So the computer must be on, started with `start_pc_and_phone.bat`, and on the same Wi-Fi as the phone.

### Put it on the phone

The easy way is to scan a QR code:

1. On the computer, double-click `start_pc_and_phone.bat`. A QR code appears in the black window, and the
   sign-in page that opens in the browser shows the same code under **Get the app on your phone**. (It is on
   the **About** page as well.)
2. Connect the phone to the same Wi-Fi as the computer and scan the code with the phone's camera. The download
   of `DiaCare_AI.apk` starts. The browser warns about the file type; keep the file.
3. Open the downloaded file. Android asks once whether this browser may install apps: allow it, then tap
   **Install**. If Play Protect asks about an unknown developer, choose to install anyway.

No scanner on the phone? Type the address shown under the QR code (for example `http://192.168.1.20:8000`)
into the phone's browser, tap **Get the Android app**, then **Download DiaCare_AI.apk**.

The QR code only appears when DiaCare was started with `start_pc_and_phone.bat`. The one on the sign-in page
always points at the computer's current address, so it stays right when the computer joins another network,
such as the phone's hotspot. The one in the black window is drawn once, when DiaCare starts: after changing
network, use the sign-in page, or close the window and start again.

Or copy `dist\DiaCare_AI.apk` to the phone yourself, by USB cable, e-mail or a chat app, and open it there.

### Connect it to the computer

Open **DiaCare AI** on the phone. The first time, it asks where the computer is:

- Tap **Find it on this Wi-Fi**. The app looks for the computer by itself; it takes a few seconds.
- Or type the address that `start_pc_and_phone.bat` printed, for example `192.168.1.20:8000`, and tap **Connect**.

The app remembers the computer. To switch to another one, use **Change computer** on the sign-in page or at
the bottom of the menu.

### If the app cannot find or reach the computer

| Check | Why |
|---|---|
| Is `start_pc_and_phone.bat` running, not plain `start_pc_only.bat`? | `start_pc_only.bat` only accepts connections from the computer itself. If a `start_pc_only.bat` window is open, close it first, then run `start_pc_and_phone.bat` |
| Does the address printed by `start_pc_and_phone.bat` end in `:8001` or higher? | Another DiaCare window is still open. The app tries ports 8000 to 8004 by itself, but it is cleaner to close every DiaCare window and start `start_pc_and_phone.bat` once |
| Are the phone and the computer on the same Wi-Fi? | Mobile data, or a different network, cannot reach the computer |
| Is the black window of `start_pc_and_phone.bat` still open? | The phone, the QR code and the app only work while DiaCare is running. A sign-in page left open in the browser still shows the QR code after the window was closed, but the link then leads nowhere |
| Did you allow Python through Windows Firewall? | Windows asks the first time `start_pc_and_phone.bat` runs. Choose **Allow**. If it lists *Private* and *Public* networks, tick both: a phone hotspot usually counts as public |
| Does the Wi-Fi keep devices apart? | Many college and guest networks do. Turn on the phone's hotspot, connect the computer to it, and try again |
| Does the address open in the phone's browser? | If the browser cannot open it either, the problem is the network, not the app |
| Did the computer change network after the app was set up? | Its address changed. Tap **Change computer** in the app and use **Find it on this Wi-Fi** again |

### Good to know

- The connection is plain http on your local network and the app is signed with a debug key. It is for
  demonstrations, not for real patient data, and it is not on the Play Store.
- Photos you take through the app are kept in the phone's `Pictures\DiaCare` folder. Delete them there if you
  do not want them on the phone.
- The app asks for no permissions except network access. The camera app takes the picture, not DiaCare.

---

## The scripts folder

Every script here finds the project by itself, so you can double-click it or run it from any folder.
All of them need DiaCare to have been started once before, with either start file.

### `scripts\setup.bat`

**When:** you want a computer prepared before a demonstration, so that nothing has to be downloaded in front
of the audience. Not needed otherwise: both start files do the same on their first run.

**How:** double-click it. For retraining as well, run `scripts\setup.bat full` from a Command Prompt; that also
installs scikit-learn (about 60 MB more).

### `scripts\train_model.bat`

**When:** you want to show the model being trained and evaluated, or you changed `ml\train.py` or the dataset.
The app already ships with a trained model, so this is optional.

**How:** double-click it. The first time it installs scikit-learn (about 60 MB, needs internet). Training
compares five model families with nested cross-validation and takes about two minutes. Add `--jobs 4` in a
Command Prompt to use four processor cores.

**What you get:** `ml\model\model.json` (the model the app uses), `ml\model\evaluation.json` (the figures on
the app's *Model and evidence* page) and `ml\model\EVALUATION.md` (tables for your report). The running app
picks up the new model at the next screening; no restart is needed. Training is seeded, so the same data gives
the same model every time.

### `scripts\run_tests.bat`

**When:** after you change any code, before a demonstration, or when asked to show testing.

**How:** double-click it. It runs 446 automated tests in one to two minutes and ends with
`All tests passed.` or a list of what failed. The tests use their own temporary database and never touch your
data. Add `-v` in a Command Prompt to see each test by name.

### `scripts\manage.bat`

**When:** you need to create accounts from outside the app, rescue a forgotten administrator password, remove
or restore the demo data, or clean up old data.

**How:** this one takes a command, so run it from a Command Prompt in the project folder:

| Command | What it does |
|---|---|
| `scripts\manage.bat` | List the commands |
| `scripts\manage.bat status` | Show users, model version, text recognition and package versions |
| `scripts\manage.bat create-user --role admin --email you@example.org --name "Your Name"` | Create an account (role: `admin`, `doctor` or `patient`). It asks for a password; leave it empty to get a temporary one |
| `scripts\manage.bat reset-password --email you@example.org` | Set a new password, and unlock and reactivate the account |
| `scripts\manage.bat remove-demo` | Delete the demo accounts and all their data |
| `scripts\manage.bat seed-demo` | Create the demo accounts again |
| `scripts\manage.bat retention --dry-run` | Show what the clean-up would delete |
| `scripts\manage.bat retention` | Delete audit entries older than a year, unconfirmed uploads older than 90 days, old sensor data and orphaned files |
| `scripts\manage.bat make-samples` | Regenerate the sample lab report PDF in `samples` |

Day-to-day user management (create users, reset passwords, unlock, deactivate) is easier inside the app:
sign in as administrator and open **Users**.

### `scripts\make_offline_bundle.bat`

**When:** the computer you will demonstrate on has no internet.

**How:** see [No internet on the other computer](#no-internet-on-the-other-computer).

### `scripts\build_apk.bat`

**When:** you changed something in the `android` folder (the app's screens, texts, icon or code) and need a new
`dist\DiaCare_AI.apk`. Not needed otherwise: a built app is already in `dist`. Changes to the web pages do not
need a rebuild, because the app shows whatever the computer serves.

**How:** double-click it. No Android Studio and no Gradle are needed. The first time on a computer it offers to
download the build tools into `android\.tools`: a Java kit (Eclipse Temurin 17) and two Android SDK packages,
about 320 MB to download and 530 MB on disk. Nothing is installed system-wide; delete that folder to remove
them. The Android packages come from Google under the
[Android SDK licence](https://developer.android.com/studio/terms), which you accept by downloading them.
After that a build takes well under a minute.

**Good to know:** the app is signed with the key in `android\debug.keystore`. Keep that file with the project:
a phone only accepts an update that is signed with the same key as the installed app. Without it, uninstall
the app from the phone before installing the new build. The key is not part of the public repository: a fresh
copy of the project creates its own on the first build.

---

## Common situations

### Demonstration day

1. The day before, on the demonstration computer: double-click `start_pc_only.bat` once so everything is installed.
   If you will retrain the model live, also double-click `scripts\train_model.bat` once.
2. Double-click `scripts\run_tests.bat` and check it ends with `All tests passed.`
3. For fresh demo data, close the app, delete the `instance` folder and start again.
4. On the day: double-click `start_pc_only.bat`. To show it on a phone as well, use `start_pc_and_phone.bat` instead,
   and install the Android app on the phone beforehand (see [The Android app](#the-android-app)). Test the
   phone on the Wi-Fi of the room: if that network keeps devices apart, use the phone's hotspot.
5. Try the upload with the files in `samples`: the PDF shows text extraction, the PNG shows text recognition
   from a photo.

### No internet on the other computer

1. On a computer **with** internet: double-click `start_pc_only.bat` once, then `scripts\make_offline_bundle.bat`.
   It downloads every package, scikit-learn included (about 70 MB), into a folder named `wheels`.
2. Copy the whole DiaCare folder, including `wheels` but without `.venv` and `android\.tools`, to the other computer.
3. Double-click `start_pc_only.bat` there. It sees the `wheels` folder and installs from it without internet.

The other computer needs Python installed, in the **same version** (for example 3.13) on 64-bit Windows.

### Forgotten administrator password

```
scripts\manage.bat reset-password --email admin@diacare.demo
```

Other users: sign in as administrator, open **Users**, choose the account and press **Reset password**. The
user gets a temporary password and must choose a new one at the next sign-in.

### Before entering real data

1. Create your own administrator: `scripts\manage.bat create-user --role admin --email you@example.org --name "Your Name"`
2. Sign in with it, open **Overview** and press **Remove the demo accounts**. Their password is public.
3. Have a clinician review `diacare\clinical\thresholds.json` and the recommendation texts first. This is an
   academic prototype, not a medical device.

### Something went wrong

| What you see | What to do |
|---|---|
| "Python 3.10 or newer was not found" | Install Python, tick "Add python.exe to PATH", then start DiaCare again |
| "The packages could not be installed" | Check the internet connection and start again. Behind a college proxy, use the offline bundle above |
| "The DiaCare AI files were not found next to this file" | You started it from inside a `.zip`. Extract the whole folder first |
| The browser does not open | Open the address printed in the black window yourself, usually <http://127.0.0.1:8000> |
| "DiaCare AI is already running in another window" | Nothing is wrong: the running copy is opened. To restart, close that window first |
| "Port 8000 is already in use by another program" | Nothing to do: the next free port is used and printed |
| The phone cannot open DiaCare although it works on the computer | It was started with `start_pc_only.bat`. Close it and use `start_pc_and_phone.bat` |
| "This form has expired" in the app | Reload the page and try again |
| An account is locked | Wait 15 minutes, or unlock it as administrator under **Users** |
| A photo of a report gives no values | Retake it straight-on in good light, filling the frame; or type the values in |
| The phone cannot open the address | Is the black window still open? Same Wi-Fi? Allow Python through Windows Firewall (private and public networks) |
| A page looks unchanged after editing a template | Restart the app: pages are cached while it runs |
| A script says "DiaCare AI is not set up yet" | Start DiaCare once first, with either start file |

For what the app does, how it was built and its limitations, see [README.md](README.md).
